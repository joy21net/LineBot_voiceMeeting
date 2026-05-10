import ast
import re

# Read original
with open('app.py', 'r', encoding='utf-8') as f:
    content = f.read()

# 1. Imports
imports = """
import sqlite3
import unicodedata
import uuid
import subprocess
import io
import requests as http_requests
from PIL import Image, ImageDraw, ImageFont
from urllib.parse import quote
import imageio_ffmpeg
from mutagen.mp4 import MP4
from linebot.v3.messaging.models import ImageMessage, AudioMessage, ShowLoadingAnimationRequest
"""
# prevent double imports
if "import sqlite3" not in content:
    content = re.sub(r'(from linebot\.v3\.messaging\.models import \()', imports + r'\1', content)

# 2. DB Path & init_db call
db_path_code = """
OPENAI_API_KEY = os.getenv('OPENAI_API_KEY')

DB_PATH = os.path.join(os.path.dirname(__file__), "db.sqlite3")
"""
if "DB_PATH =" not in content:
    content = content.replace("OPENAI_API_KEY = os.getenv('OPENAI_API_KEY')", db_path_code)

# 3. New Functions
with open('extracted_funcs.py', 'r', encoding='utf-8') as f:
    ext_data = f.read()

funcs = {}
current_fn = None
lines = []
for line in ext_data.split('\n'):
    if line.startswith('--- ') and line.endswith(' ---'):
        if current_fn:
            funcs[current_fn] = '\n'.join(lines).strip()
        current_fn = line[4:-4]
        lines = []
    else:
        lines.append(line)
if current_fn:
    funcs[current_fn] = '\n'.join(lines).strip()

new_funcs_code = "\n\n".join([
    funcs['init_db'],
    funcs['get_user_settings'],
    funcs['set_user_setting'],
    funcs['generate_tts_audio'],
    funcs['get_jp_font'],
    funcs['get_kr_font'],
    funcs['generate_picture_card'],
    funcs['generate_picture_card_jp']
])

if "def init_db():" not in content:
    content = content.replace("@lru_cache(maxsize=1000)\ndef get_translation_from_api", new_funcs_code + "\n\n@lru_cache(maxsize=1000)\ndef get_translation_from_api")

# 4. Replace get_translation_from_api
old_get_trans_match = re.search(r'@lru_cache\(maxsize=1000\)\ndef get_translation_from_api.*?def get_ai_response', content, re.DOTALL)
if old_get_trans_match and "return (translated_japanese, hangul_pronunciation, audio_target)" not in content:
    content = content.replace(old_get_trans_match.group(0), funcs['get_translation_from_api'] + "\n\ndef get_ai_response")

# 5. Replace translate_text
old_trans_text_match = re.search(r'def translate_text\(text, user_id\):.*?def detect_language', content, re.DOTALL)
if old_trans_text_match and "settings.get('pronunciation', False)" not in content:
    content = content.replace(old_trans_text_match.group(0), funcs['translate_text'] + "\n\n\ndef detect_language")

# 6. Extract handle_message from LineBotGitHub/app.py
path_git = "/Users/ijoy/Documents/LineBotGitHub/app.py"
with open(path_git, "r", encoding="utf-8") as f:
    tree = ast.parse(f.read())

handle_msg_code = ""
for node in ast.walk(tree):
    if isinstance(node, ast.FunctionDef) and node.name == "handle_message":
        handle_msg_code = ast.unparse(node)

# We need to preserve the decorator for handle_message
# replace handle_message in content
old_handle_match = re.search(r'@handler\.add\(MessageEvent, message=TextMessageContent\)\ndef handle_message\(event\):.*?(?=\n# 외부로 분리된 앱 라우트들을 초기화합니다|\nfrom routes import init_routes)', content, re.DOTALL)

if old_handle_match:
    content = content.replace(old_handle_match.group(0), "@handler.add(MessageEvent, message=TextMessageContent)\n" + handle_msg_code + "\n")

# Call init_db() at the bottom
if "init_db()" not in content:
    init_code = """
init_db()

# 외부로 분리된 앱 라우트들을 초기화합니다.
"""
    content = content.replace("# 외부로 분리된 앱 라우트들을 초기화합니다.", init_code)


with open('app.py', 'w', encoding='utf-8') as f:
    f.write(content)
