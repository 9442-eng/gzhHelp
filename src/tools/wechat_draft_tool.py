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
    # 先去除HTML标签
    text_content = _strip_html_tags(content)
    # 去除多余空格和换行
    text_content = ' '.join(text_content.split())
    # 截取摘要
    if len(text_content) > max_length:
        return text_content[:max_length] + "..."
    return text_content

@tool
def send_to_wechat_draft(title: str, content: str, author: str = "原创") -> str:
    """
    将公众号文章发送到微信公众号草稿箱。

    Args:
        title: 文章标题
        content: 文章内容（HTML格式或纯文本）
        author: 文章作者，默认为"原创"

    Returns:
        返回草稿创建结果，包含media_id等信息
    """
    client = Client()
    access_token = client.get_integration_credential("integration-wechat-official-account")

    # 生成图片提示词
    image_prompt = f"为微信公众号文章生成一张封面图，主题：{title}。风格简洁、现代、专业，适合商业或知识分享类公众号。"

    try:
        # 步骤1: 生成图片
        base_url = os.getenv("COZE_INTEGRATION_BASE_URL")
        api_key = client.get_access_token()
        headers = {
            "Content-Type": "application/json",
            "Authorization": "Bearer " + api_key
        }
        image_request = {
            "model": "doubao-seedream-4-0-250828",
            "prompt": image_prompt,
        }
        img_response = requests.post(f'{base_url}/api/v3/images/generations', json=image_request, headers=headers, timeout=30)
        img_response.raise_for_status()
        img_data = img_response.json()

        if "error" in img_data:
            raise Exception(f"图片生成失败: {img_data['error']['message']}")

        img_url = img_data["data"][0]["url"]

        # 步骤2: 上传永久图片素材
        img_resp = requests.get(img_url, timeout=30)
        img_resp.raise_for_status()
        files = {"media": ("cover.jpg", img_resp.content)}

        perm_url = f"https://api.weixin.qq.com/cgi-bin/material/add_material?access_token={access_token}&type=image"
        perm_response = requests.post(perm_url, files=files, timeout=30)
        perm_response.raise_for_status()
        perm_data = perm_response.json()

        if perm_data.get("errcode", 0) != 0:
            raise Exception(f"上传永久图片失败: {perm_data}")

        media_id = perm_data.get("media_id")

        # 步骤3: 构造文章对象
        article = {
            "title": title,
            "author": author,
            "content": content,
            "thumb_media_id": media_id,
            "digest": _generate_digest(content),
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

        return f"✅ 草稿创建成功！\n草稿ID: {draft_media_id}\n标题: {title}\n您可以前往微信公众号后台查看和编辑草稿。"

    except Exception as e:
        return f"❌ 创建草稿失败: {str(e)}"
