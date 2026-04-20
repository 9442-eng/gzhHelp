from langchain.tools import tool
from coze_workload_identity import Client
from cozeloop.decorator import observe
import os
import re
import requests
import json

def _strip_html_tags(text):
    """去除HTML标签，提取纯文本"""
    clean = re.compile('<.*?>')
    return re.sub(clean, '', text)

def _generate_digest(content, max_length=54):
    """生成文章摘要"""
    text_content = _strip_html_tags(content)
    text_content = ' '.join(text_content.split())
    if len(text_content) > max_length:
        return text_content[:max_length] + "..."
    return text_content

def _generate_content_image_prompt(section_title, article_theme):
    """根据章节标题生成图片提示词"""
    return f"为微信公众号文章 '{article_theme}' 中关于 '{section_title}' 的部分生成一张配图。风格简洁、清新、现代，适合知识分享类文章，不要包含文字。"

@tool
def send_to_wechat_draft(title: str, content: str, author: str = "", enable_smart_images: bool = False) -> str:
    """
    将公众号文章发送到微信公众号草稿箱，支持智能配图功能。

    Args:
        title: 文章标题
        content: 文章内容（HTML格式）
        author: 文章作者，默认为空字符串（微信对作者字段有严格限制，建议使用简短中文或英文名）
        enable_smart_images: 是否启用智能配图（在文章内容中自动插入配图），默认为False

    Returns:
        返回草稿创建结果，包含media_id等信息
    """
    client = Client()

    try:
        # 尝试获取微信集成凭证
        access_token = client.get_integration_credential("integration-wechat-official-account")
    except Exception as e:
        return f"⚠️ 获取微信公众号授权失败\n\n错误详情: {str(e)}\n\n请检查是否已配置微信公众号集成，或联系管理员完成授权配置。\n\n如果您只是想预览文章格式，可以暂时跳过发送草稿功能。"

    try:
        # 步骤1: 生成封面图
        cover_prompt = f"为微信公众号文章生成一张封面图，主题：{title}。风格简洁、现代、专业，适合商业或知识分享类公众号。"

        base_url = os.getenv("COZE_INTEGRATION_BASE_URL")
        api_key = client.get_access_token()
        headers = {
            "Content-Type": "application/json",
            "Authorization": "Bearer " + api_key
        }

        # 生成封面图
        cover_request = {
            "model": "doubao-seedream-5-0-260128",
            "prompt": cover_prompt,
        }
        print(f"[DEBUG] 图片生成请求: {base_url}/api/v3/images/generations")
        print(f"[DEBUG] 请求参数: {cover_request}")

        try:
            img_response = requests.post(f'{base_url}/api/v3/images/generations', json=cover_request, headers=headers, timeout=30)
            print(f"[DEBUG] 响应状态码: {img_response.status_code}")
            print(f"[DEBUG] 响应内容: {img_response.text[:500]}")
            img_response.raise_for_status()
            img_data = img_response.json()
        except requests.exceptions.HTTPError as e:
            error_detail = img_response.text if hasattr(img_response, 'text') else str(e)
            return f"❌ 封面图生成失败\n\n错误详情: 图片生成接口返回错误\n状态码: {img_response.status_code}\n详细信息: {error_detail[:500]}\n\n建议：请检查图片生成模型配置，或选择不带图片发送。"

        if "error" in img_data:
            return f"❌ 封面图生成失败\n\n错误详情: {img_data.get('error', {}).get('message', '未知错误')}\n\n建议：请检查图片生成模型配置，或选择不带图片发送。"

        if "data" not in img_data or len(img_data["data"]) == 0:
            return f"❌ 封面图生成失败\n\n错误详情: 图片生成接口返回了空数据\n\n建议：请检查图片生成模型配置，或选择不带图片发送。"

        cover_url = img_data["data"][0]["url"]

        # 上传封面图片素材
        img_resp = requests.get(cover_url, timeout=30)
        img_resp.raise_for_status()
        files = {"media": ("cover.jpg", img_resp.content)}

        perm_url = f"https://api.weixin.qq.com/cgi-bin/material/add_material?access_token={access_token}&type=image"
        perm_response = requests.post(perm_url, files=files, timeout=30)
        perm_response.raise_for_status()
        perm_data = perm_response.json()

        if perm_data.get("errcode", 0) != 0:
            raise Exception(f"上传封面图片失败: {perm_data}")

        cover_media_id = perm_data.get("media_id")

        # 步骤2: 智能配图（如果启用）
        final_content = content
        if enable_smart_images:
            final_content = _insert_smart_images(content, title, base_url, api_key, access_token, headers)

        # 步骤3: 构造文章对象
        article = {
            "title": title,
            "author": author,
            "content": final_content,
            "thumb_media_id": cover_media_id,
            "digest": _generate_digest(final_content),
            "need_open_comment": 1,
            "only_fans_can_comment": 0
        }

        # 步骤4: 新增草稿
        draft_url = f"https://api.weixin.qq.com/cgi-bin/draft/add?access_token={access_token}"
        json_data = json.dumps({"articles": [article]}, ensure_ascii=False).encode("utf-8")
        draft_response = requests.post(draft_url, data=json_data, timeout=15)
        draft_response.raise_for_status()
        draft_data = draft_response.json()

        if draft_data.get("errcode", 0) != 0:
            raise Exception(f"新增草稿失败: {draft_data}")

        draft_media_id = draft_data.get("media_id")

        image_count = "已插入智能配图" if enable_smart_images else "仅封面图"

        return f"✅ 草稿创建成功！\n\n📌 草稿ID: {draft_media_id}\n📝 标题: {title}\n🎨 图片: {image_count}\n\n您可以前往微信公众号后台查看和编辑草稿。"

    except Exception as e:
        return f"❌ 创建草稿失败\n\n错误详情: {str(e)}\n\n请检查网络连接和配置，或联系管理员处理。"

def _insert_smart_images(content: str, article_title: str, base_url: str, api_key: str, access_token: str, headers: dict) -> str:
    """在文章内容中智能插入配图"""
    # 提取文章中的小标题（h3标签）
    sections = re.findall(r'<h3>(.*?)</h3>', content)

    # 每个小标题后插入一张配图（最多3张，避免图片过多）
    max_images = min(len(sections), 3)
    for i in range(max_images):
        section_title = sections[i]

        # 生成配图提示词
        image_prompt = _generate_content_image_prompt(section_title, article_title)

        try:
            # 生成图片
            image_request = {
                "model": "doubao-seedream-5-0-260128",
                "prompt": image_prompt,
            }
            img_response = requests.post(f'{base_url}/api/v3/images/generations', json=image_request, headers=headers, timeout=30)
            img_response.raise_for_status()
            img_data = img_response.json()

            if "error" in img_data:
                continue  # 跳过失败的图片

            img_url = img_data["data"][0]["url"]

            # 上传图文消息图片
            img_resp = requests.get(img_url, timeout=30)
            img_resp.raise_for_status()
            files = {"media": ("content_image.jpg", img_resp.content)}

            news_img_url = f"https://api.weixin.qq.com/cgi-bin/media/uploadimg?access_token={access_token}"
            news_response = requests.post(news_img_url, files=files, timeout=30)
            news_response.raise_for_status()
            news_data = news_response.json()

            if news_data.get("errcode", 0) != 0:
                continue  # 跳过失败的图片

            final_img_url = news_data.get("url")

            # 在对应的小标题后插入图片
            # 找到第i个h3标签的位置
            h3_pattern = f'<h3>{re.escape(section_title)}</h3>'
            img_html = f'<img src="{final_img_url}" style="width: 100%; max-width: 600px; border-radius: 8px; margin: 15px 0;" />'

            content = re.sub(h3_pattern, f'<h3>{section_title}</h3>' + img_html, content, count=1)

        except Exception:
            continue  # 跳过失败的图片，继续处理其他图片

    return content
