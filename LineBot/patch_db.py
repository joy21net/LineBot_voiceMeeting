import re

with open('app.py', 'r', encoding='utf-8') as f:
    content = f.read()

# 1. Update init_db()
new_init_db_sql = """
            CREATE TABLE IF NOT EXISTS translation_cache (
                original_text TEXT PRIMARY KEY,
                source_lang TEXT,
                target_lang TEXT,
                translated_text TEXT,
                pronunciation TEXT,
                audio_target TEXT,
                usage_count INTEGER DEFAULT 1,
                created_at TEXT DEFAULT (datetime('now', 'localtime')),
                updated_at TEXT DEFAULT (datetime('now', 'localtime'))
            )
"""
if "translation_cache" not in content:
    content = content.replace(
        "CREATE TABLE IF NOT EXISTS user_settings (",
        new_init_db_sql.strip() + "\\n            );\\n\\n            CREATE TABLE IF NOT EXISTS user_settings ("
    )

# 2. Add Helper Functions
helpers = """
def normalize_text(text):
    text = text.strip()
    text = re.sub(r'\\s{2,}', ' ', text)
    return text

def get_cached_translation(normalized_text, source_lang, target_lang):
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            'SELECT * FROM translation_cache WHERE original_text = ? AND source_lang = ? AND target_lang = ?',
            (normalized_text, source_lang, target_lang)
        ).fetchone()
        if row:
            conn.execute(
                "UPDATE translation_cache SET usage_count = usage_count + 1, updated_at = datetime('now','localtime') WHERE original_text = ?",
                (normalized_text,)
            )
            conn.commit()
            return row['translated_text'], row['pronunciation'], row['audio_target']
    return None

def save_translation_cache(normalized_text, source_lang, target_lang, translated_text, pronunciation, audio_target):
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute('''
            INSERT INTO translation_cache (original_text, source_lang, target_lang, translated_text, pronunciation, audio_target, usage_count)
            VALUES (?, ?, ?, ?, ?, ?, 1)
        ''', (normalized_text, source_lang, target_lang, translated_text, pronunciation, audio_target))
        conn.commit()
"""

# Replace translate_text completely
new_translate_text = """
def translate_text(text, user_id):
    source_lang = detect_language(text)
    target_lang = '일본어' if source_lang == '한국어' else '한국어'
    
    is_single_line = len(text.splitlines()) == 1
    normalized_text = normalize_text(text) if is_single_line else text
    
    cached = get_cached_translation(normalized_text, source_lang, target_lang) if is_single_line else None
    
    if cached:
        translated_text, pron_text, audio_target = cached
        app.logger.info(f'DB Cache Hit: {normalized_text}')
    else:
        translated_text, pron_text, audio_target = get_translation_from_api(text, source_lang, target_lang)
        if is_single_line and translated_text:
            try:
                save_translation_cache(normalized_text, source_lang, target_lang, translated_text, pron_text, audio_target)
            except Exception as e:
                app.logger.error(f'Failed to save to translation_cache: {e}')
    
    settings = get_user_settings(user_id)
    if settings.get('pronunciation', False) and pron_text:
        display_text = f'{translated_text}\\n{pron_text}'
    else:
        display_text = translated_text
        
    app.logger.info(f'번역 결과: {display_text}')
    return (display_text, audio_target)
"""

if "def normalize_text" not in content:
    old_trans_text_match = re.search(r'def translate_text\(text, user_id\):.*?def detect_language', content, re.DOTALL)
    if old_trans_text_match:
        content = content.replace(old_trans_text_match.group(0), helpers + "\n" + new_translate_text + "\n\n\ndef detect_language")

with open('app.py', 'w', encoding='utf-8') as f:
    f.write(content)
