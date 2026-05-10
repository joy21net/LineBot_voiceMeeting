--- init_db ---
def init_db():
    """DB 초기화 - user_settings 테이블 생성"""
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("\n            CREATE TABLE IF NOT EXISTS user_settings (\n                user_id      TEXT PRIMARY KEY,\n                translation  INTEGER NOT NULL DEFAULT 1,\n                pronunciation INTEGER NOT NULL DEFAULT 0,\n                voice        INTEGER NOT NULL DEFAULT 0,\n                updated_at   TEXT DEFAULT (datetime('now', 'localtime'))\n            )\n        ")
        conn.execute("\n            UPDATE user_settings\n            SET translation = 1, pronunciation = 0, voice = 0,\n                updated_at = datetime('now','localtime')\n        ")
        conn.commit()
    app.logger.info(f'DB 초기화 완료: {DB_PATH}')


--- get_user_settings ---
def get_user_settings(user_id):
    """DB에서 사용자 설정 조회. 없으면 기본값(통역 ON, 발음/음성 OFF)으로 신규 생성."""
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute('SELECT * FROM user_settings WHERE user_id = ?', (user_id,)).fetchone()
        if row is None:
            conn.execute('INSERT INTO user_settings (user_id, translation, pronunciation, voice) VALUES (?, 1, 0, 0)', (user_id,))
            conn.commit()
            return {'translation': True, 'pronunciation': False, 'voice': False}
        return {'translation': bool(row['translation']), 'pronunciation': bool(row['pronunciation']), 'voice': bool(row['voice'])}


--- set_user_setting ---
def set_user_setting(user_id, key, value):
    """DB에서 특정 설정 키 값을 업데이트."""
    allowed_keys = {'translation', 'pronunciation', 'voice'}
    if key not in allowed_keys:
        raise ValueError(f'Unknown setting key: {key}')
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute('INSERT OR IGNORE INTO user_settings (user_id) VALUES (?)', (user_id,))
        conn.execute(f"UPDATE user_settings SET {key} = ?, updated_at = datetime('now','localtime') WHERE user_id = ?", (1 if value else 0, user_id))
        conn.commit()


--- generate_tts_audio ---
def generate_tts_audio(text, voice='nova'):
    unique_id = uuid.uuid4().hex
    aac_filename = f'temp_{unique_id}.aac'
    m4a_filename = f'tts_{unique_id}.m4a'
    aac_filepath = os.path.join('static', aac_filename)
    m4a_filepath = os.path.join('static', m4a_filename)
    if not os.path.exists('static'):
        os.makedirs('static')
    response = client.audio.speech.create(model='tts-1', voice=voice, input=text, response_format='aac', speed=0.85)
    response.stream_to_file(aac_filepath)
    exe = imageio_ffmpeg.get_ffmpeg_exe()
    subprocess.run([exe, '-y', '-i', aac_filepath, '-c:a', 'copy', m4a_filepath], check=True)
    if os.path.exists(aac_filepath):
        try:
            os.remove(aac_filepath)
        except:
            pass
    try:
        audio = MP4(m4a_filepath)
        duration_ms = int(audio.info.length * 1000)
    except Exception:
        duration_ms = 3000
    return (m4a_filename, duration_ms)


--- get_jp_font ---
def get_jp_font(size):
    """일본어 전용 폰트 로드"""
    font_paths = ['C:/Windows/Fonts/meiryo.ttc', 'C:/Windows/Fonts/YuGothM.ttc', 'C:/Windows/Fonts/msgothic.ttc', '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc', '/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc']
    for path in font_paths:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    return ImageFont.load_default()


--- get_kr_font ---
def get_kr_font(size):
    """한국어 전용 폰트 로드"""
    font_paths = ['C:/Windows/Fonts/malgun.ttf', 'C:/Windows/Fonts/malgunbd.ttf', 'C:/Windows/Fonts/gulim.ttc', 'C:/Windows/Fonts/batang.ttc', '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc', '/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc']
    for path in font_paths:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    return ImageFont.load_default()


--- generate_picture_card ---
def generate_picture_card(korean_word):
    """한국어 단어를 받아 DALL-E 이미지 + 일본어/발음 합성 이미지 생성"""
    trans_response = client.chat.completions.create(model='gpt-4o-mini', messages=[{'role': 'system', 'content': 'Translate the given Korean word to Japanese. Output EXACTLY two lines:\nLine 1: The Japanese word (use kanji if commonly written in kanji)\nLine 2: The hiragana reading\nNo other text, no punctuation, no explanation.'}, {'role': 'user', 'content': korean_word}])
    content = trans_response.choices[0].message.content.strip()
    lines = content.split('\n')
    japanese_word = lines[0].strip()
    hiragana = lines[1].strip() if len(lines) > 1 else japanese_word
    korean_pron = japanese_to_korean_pronunciation(hiragana)
    app.logger.info(f'그림 카드 생성: {korean_word} → {japanese_word} ({hiragana}) [{korean_pron}]')
    image_response = client.images.generate(model='dall-e-3', prompt=f'A cute, colorful, high-quality illustration of a {korean_word}. Clean and simple style, white or light solid background. IMPORTANT: The image must contain ABSOLUTELY NO text, NO letters, NO words, NO characters, NO writing, NO signs, NO labels, NO watermarks of any kind. Pure illustration only.', size='1024x1024', quality='standard', n=1)
    temp_url = image_response.data[0].url
    img_data = http_requests.get(temp_url).content
    ai_image = Image.open(io.BytesIO(img_data)).convert('RGB')
    text_area_height = 220
    combined_width = ai_image.width
    combined_height = ai_image.height + text_area_height
    combined = Image.new('RGB', (combined_width, combined_height), '#FFFFFF')
    combined.paste(ai_image, (0, 0))
    draw = ImageDraw.Draw(combined)
    font_jp = get_jp_font(64)
    font_pron = get_kr_font(48)
    if japanese_word != hiragana:
        jp_display = f'{japanese_word}（{hiragana}）'
    else:
        jp_display = japanese_word
    jp_bbox = draw.textbbox((0, 0), jp_display, font=font_jp)
    jp_text_width = jp_bbox[2] - jp_bbox[0]
    jp_x = (combined_width - jp_text_width) // 2
    jp_y = ai_image.height + 30
    draw.text((jp_x, jp_y), jp_display, fill='#1a1a2e', font=font_jp)
    pron_display = f'({korean_pron})'
    pron_bbox = draw.textbbox((0, 0), pron_display, font=font_pron)
    pron_text_width = pron_bbox[2] - pron_bbox[0]
    pron_x = (combined_width - pron_text_width) // 2
    pron_y = jp_y + 80
    draw.text((pron_x, pron_y), pron_display, fill='#e94560', font=font_pron)
    line_y = ai_image.height + 10
    draw.line([(50, line_y), (combined_width - 50, line_y)], fill='#cccccc', width=2)
    if not os.path.exists('static'):
        os.makedirs('static')
    filename = f'{korean_word}.png'
    filepath = os.path.join('static', filename)
    combined.save(filepath, 'PNG', quality=95)
    return filename


--- generate_picture_card_jp ---
def generate_picture_card_jp(japanese_word):
    """일본어 단어를 받아 DALL-E 이미지 + 한국어 번역 합성 이미지 생성"""
    trans_response = client.chat.completions.create(model='gpt-4o-mini', messages=[{'role': 'system', 'content': 'Translate the given Japanese word to Korean. Output EXACTLY one line:\nThe Korean translation of the word.\nNo other text, no punctuation, no explanation.'}, {'role': 'user', 'content': japanese_word}])
    korean_word = trans_response.choices[0].message.content.strip()
    has_kanji = bool(re.search('[\\u4e00-\\u9faf]', japanese_word))
    hiragana = japanese_word
    if has_kanji:
        reading_response = client.chat.completions.create(model='gpt-4o-mini', messages=[{'role': 'system', 'content': 'Output ONLY the hiragana reading of the given Japanese word. No other text.'}, {'role': 'user', 'content': japanese_word}])
        hiragana = reading_response.choices[0].message.content.strip()
    korean_pron = japanese_to_korean_pronunciation(hiragana)
    app.logger.info(f'그림 카드(JP) 생성: {japanese_word} ({hiragana}) → {korean_word} [{korean_pron}]')
    image_response = client.images.generate(model='dall-e-3', prompt=f'A cute, colorful, high-quality illustration of a {korean_word}. Clean and simple style, white or light solid background. IMPORTANT: The image must contain ABSOLUTELY NO text, NO letters, NO words, NO characters, NO writing, NO signs, NO labels, NO watermarks of any kind. Pure illustration only.', size='1024x1024', quality='standard', n=1)
    temp_url = image_response.data[0].url
    img_data = http_requests.get(temp_url).content
    ai_image = Image.open(io.BytesIO(img_data)).convert('RGB')
    text_area_height = 280
    combined_width = ai_image.width
    combined_height = ai_image.height + text_area_height
    combined = Image.new('RGB', (combined_width, combined_height), '#FFFFFF')
    combined.paste(ai_image, (0, 0))
    draw = ImageDraw.Draw(combined)
    font_jp = get_jp_font(60)
    font_kr = get_kr_font(56)
    font_pron = get_kr_font(40)
    line_y = ai_image.height + 10
    draw.line([(50, line_y), (combined_width - 50, line_y)], fill='#cccccc', width=2)
    if has_kanji and japanese_word != hiragana:
        jp_display = f'{japanese_word}（{hiragana}）'
    else:
        jp_display = japanese_word
    jp_bbox = draw.textbbox((0, 0), jp_display, font=font_jp)
    jp_text_width = jp_bbox[2] - jp_bbox[0]
    jp_x = (combined_width - jp_text_width) // 2
    jp_y = ai_image.height + 25
    draw.text((jp_x, jp_y), jp_display, fill='#1a1a2e', font=font_jp)
    pron_display = f'({korean_pron})'
    pron_bbox = draw.textbbox((0, 0), pron_display, font=font_pron)
    pron_text_width = pron_bbox[2] - pron_bbox[0]
    pron_x = (combined_width - pron_text_width) // 2
    pron_y = jp_y + 70
    draw.text((pron_x, pron_y), pron_display, fill='#888888', font=font_pron)
    kr_bbox = draw.textbbox((0, 0), korean_word, font=font_kr)
    kr_text_width = kr_bbox[2] - kr_bbox[0]
    kr_x = (combined_width - kr_text_width) // 2
    kr_y = pron_y + 55
    draw.text((kr_x, kr_y), korean_word, fill='#e94560', font=font_kr)
    if not os.path.exists('static'):
        os.makedirs('static')
    filename = f'{japanese_word}.png'
    filepath = os.path.join('static', filename)
    combined.save(filepath, 'PNG', quality=95)
    return filename


--- get_translation_from_api ---
@lru_cache(maxsize=1000)
def get_translation_from_api(text, source_lang, target_lang):
    if source_lang == '한국어':
        instructions = '\nYou are a professional translator.\nTask: Translate Korean to Japanese.\n\nRules:\n1. Output ONLY the natural Japanese translation of the input, preserving the EXACT same line breaks, blank lines, and indentation/spacing structure as the original input.\n2. CRITICAL: Do NOT output any explanations, English text, phonetic pronunciations, or extra lines. Just the translated Japanese text.\n\nExample Structure:\nInput: 그래\n잘 했어\nOutput: よかった\nよくやったね\n'
        response = client.chat.completions.create(model='gpt-5.1-chat-latest', messages=[{'role': 'system', 'content': instructions.strip()}, {'role': 'user', 'content': text}])
        translated_japanese = response.choices[0].message.content.strip()
        if len(translated_japanese.splitlines()) > 3:
            return (translated_japanese, None, None)
        hangul_pronunciation = japanese_to_korean_pronunciation(translated_japanese)
        audio_target = translated_japanese if len(text.splitlines()) == 1 else None
        return (translated_japanese, hangul_pronunciation, audio_target)
    else:
        is_long = len(text.splitlines()) > 1
        if is_long:
            instructions = '\nYou are a professional translator.\nTask: Translate Japanese to Korean.\n\nRules:\n1. Output ONLY the natural Korean translation of the input, preserving the EXACT same line breaks, blank lines, and indentation/spacing structure as the original input.\n2. CRITICAL: Do NOT output any explanations, English text, phonetic pronunciations, or extra lines. Just the translated Korean text.\n'
            response = client.chat.completions.create(model='gpt-5.1-chat-latest', messages=[{'role': 'system', 'content': instructions.strip()}, {'role': 'user', 'content': text}])
            return (response.choices[0].message.content.strip(), None, None)
        else:
            instructions = '\nYou are a professional translator.\nTask: Translate Japanese to Korean.\n\nRules:\n1. First, provide the natural Korean translation of the input, preserving the exact same line breaks and structure.\n2. Then, provide the natural Japanese Katakana pronunciation of that Korean translation on the following line. Use accurate Japanese phonology to represent the pronunciation of the Korean text (e.g. \'수고했어\' -> \'スゴヘッソ\', reflecting correct phonological rules).\n3. Separate the Korean translation and Katakana pronunciation with the exact string "---" on its own line.\n4. CRITICAL: Format your output EXACTLY as follows without any prefix or brackets:\nTranslation\n---\nKatakana Pronunciation\n'
            response = client.chat.completions.create(model='gpt-5.1-chat-latest', messages=[{'role': 'system', 'content': instructions.strip()}, {'role': 'user', 'content': text}])
            content = response.choices[0].message.content.strip()
            parts = content.split('\n---\n')
            if len(parts) >= 2:
                translated_korean = parts[0].strip()
                katakana_pronunciation = parts[1].strip()
                audio_target = translated_korean if len(text.splitlines()) == 1 else None
                return (translated_korean, katakana_pronunciation, audio_target)
            else:
                return (content, None, None)


--- translate_text ---
def translate_text(text, user_id):
    source_lang = detect_language(text)
    target_lang = '일본어' if source_lang == '한국어' else '한국어'
    translated_text, pron_text, audio_target = get_translation_from_api(text, source_lang, target_lang)
    settings = get_user_settings(user_id)
    if settings.get('pronunciation', False) and pron_text:
        display_text = f'{translated_text}\n{pron_text}'
    else:
        display_text = translated_text
    app.logger.info(f'번역 결과: {display_text}')
    return (display_text, audio_target)


