import json
import ipaddress
import os
import sqlite3
import uuid
import urllib.request
import urllib.parse
import urllib.error

from flask import request, abort, render_template, jsonify, session, redirect, send_file, send_from_directory
from werkzeug.security import check_password_hash, generate_password_hash
from linebot.v3.exceptions import InvalidSignatureError

# 악성 요청을 보낸 IP들을 저장하는 차단 목록 (서버가 재시작되면 초기화됨)
blocked_ips = set()

# 차단할 악성 경로 패턴들
MALICIOUS_PATTERNS = ["../", "..\\", "/cgi-bin/", "/bin/sh", "/etc/passwd", "php", ".env"]

def _is_local_ip(ip_text):
    try:
        return ipaddress.ip_address(ip_text).is_loopback
    except (TypeError, ValueError):
        return ip_text in {"localhost"}

def _first_forwarded_ip(header_value):
    if not header_value:
        return None
    return header_value.split(",")[0].strip()

def init_routes(app, handler):
    DB_PATH = os.path.join(os.path.dirname(__file__), "db.sqlite3")
    UPLOAD_DIR = os.path.join(os.path.dirname(__file__), "file_storage")
    os.makedirs(UPLOAD_DIR, exist_ok=True)

    if not app.secret_key:
        app.secret_key = os.getenv("FILE_SERVER_SECRET", os.getenv("FLASK_SECRET_KEY", "dev-secret-change-me"))

    def _db():
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        return conn

    def _require_login():
        user = session.get("file_user")
        if not user:
            return redirect("/file")
        return None

    @app.before_request
    def filter_malicious_requests():
        # 1. 실 사용자 IP 식별 (Cloudflare/nginx 대응)
        transport_ip = request.remote_addr
        proxy_client_ip = (
            request.headers.get("CF-Connecting-IP")
            or request.headers.get("X-Real-IP")
            or _first_forwarded_ip(request.headers.get("X-Forwarded-For"))
        )
        client_ip = proxy_client_ip if _is_local_ip(transport_ip) and proxy_client_ip else transport_ip

        # 2. 전달 헤더가 없는 순수 로컬 점검/개발 요청만 자동 차단에서 제외
        if _is_local_ip(transport_ip) and not proxy_client_ip:
            return None

        # 3. 이미 차단된 IP인지 확인
        if client_ip in blocked_ips:
            app.logger.debug(f"Blocked request from {client_ip}")
            return abort(403, description="Blocked IP")

        # 4. 경로 우회 및 쉘 실행 공격 패턴 검사
        # /callback 등 정상적인 경로는 통과
        if request.path == "/callback":
            return None

        full_path = request.full_path if request.full_path else ""
        
        # 소문자로 변환하여 검사
        check_target = urllib.parse.unquote(full_path).lower()
        
        for pattern in MALICIOUS_PATTERNS:
            if pattern in check_target:
                # 악성 패턴 감지 시 IP 차단 (정상적인 사용자는 거의 발생하지 않음)
                app.logger.warning(f"[SECURITY ALERT] Malicious pattern '{pattern}' detected from IP: {client_ip}. Blocking.")
                blocked_ips.add(client_ip)
                return abort(403, description="Forbidden")

    @app.route("/")
    def root_redirect():
        return redirect("/th")

    @app.route("/th", strict_slashes=False)
    def index():
        return render_template("linbot_v5.html")

    @app.route("/jc", strict_slashes=False)
    def church_page():
        return render_template("church.html")

    @app.route("/jc/static/<path:filename>")
    def church_static(filename):
        # 다른 프로젝트의 static 폴더에서 직접 파일을 읽어옵니다.
        church_static_dir = os.path.join(os.path.dirname(__file__), "..", "voiceMeeting", "static")
        response = send_from_directory(church_static_dir, filename, max_age=0)
        if filename in {"app.js", "styles.css"}:
            response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
            response.headers["Pragma"] = "no-cache"
        return response

    @app.route("/robots.txt")
    @app.route("/favicon.ico")
    def static_from_root():
        return send_from_directory(app.root_path, request.path[1:])

    @app.route("/edu")
    def edu_page():
        return render_template("edu.html")

    @app.route("/liff")
    def liff_reserve():
        return render_template("liff/reserve.html")

    @app.route("/api/reservation", methods=["POST"])
    def api_reservation():
        data = request.get_json()
        if not data:
            return jsonify({"message": "잘못된 요청입니다."}), 400

        id_token = data.get("idToken")
        plan = data.get("plan")

        if not id_token:
            return jsonify({"message": "유효하지 않은 사용자입니다."}), 401

        verify_url = "https://api.line.me/oauth2/v2.1/verify"
        payload = {
            "id_token": id_token,
            "client_id": "2009473953"  # LINE Login 채널 ID
        }
        data_encoded = urllib.parse.urlencode(payload).encode('utf-8')
        req = urllib.request.Request(
            verify_url, 
            data=data_encoded, 
            headers={"Content-Type": "application/x-www-form-urlencoded"}
        )

        try:
            with urllib.request.urlopen(req, timeout=5) as response:
                verified = json.loads(response.read().decode('utf-8'))
                name = verified.get("name", "고객")
                
                # 여기서 DB 저장 처리 등을 할 수 있습니다.

                return jsonify({
                    "message": f"{name}님의 {plan} 예약이 저장되었습니다."
                })
        except urllib.error.HTTPError as e:
            app.logger.error(f"LINE verify error: {e.read().decode('utf-8')}")
            return jsonify({"message": "유효하지 않은 사용자입니다."}), 401
        except Exception as e:
            app.logger.error(f"Error during reservation: {e}")
            return jsonify({"message": "서버 오류가 발생했습니다."}), 500

    @app.route("/callback", methods=['POST'])
    def callback():
        # 라인 웹훅
        signature = request.headers.get('X-Line-Signature')
        body = request.get_data(as_text=True)
        
        # 1. 시그니처가 없으면 즉시 차단
        if not signature:
            abort(400)

        # 2. 배경 스레드에서 처리 (라인 타임아웃 방지)
        import threading
        def handle_in_background(body, signature, host_url):
            # 스레드 내에서 request context가 없으므로 host_url을 미리 전달받음
            try:
                # app.py의 전역 변수나 context를 통해 host_url을 전달할 수 있도록 설정
                # 여기서는 단순하게 handler가 처리하도록 함
                handler.handle(body, signature)
            except InvalidSignatureError:
                app.logger.error("Invalid signature. Please check your LINE_CHANNEL_SECRET.")
            except Exception as e:
                app.logger.error(f"Error in background task: {e}")

        # host_url 미리 추출 (https 강제)
        host_url = request.host_url
        if host_url.startswith("http://"):
            host_url = host_url.replace("http://", "https://", 1)

        # 스레드 시작
        thread = threading.Thread(target=handle_in_background, args=(body, signature, host_url))
        thread.start()

        # 라인 서버에는 즉시 응답
        return 'OK'

    # ============================================================
    # 파일 서버 UI
    # ============================================================
    @app.route("/file", methods=["GET"])
    @app.route("/file/", methods=["GET"])
    def file_login_page():
        if session.get("file_user"):
            return redirect("/file/app")
        return render_template("file_server/login.html", title="나의 파일 서버")

    @app.route("/file/logout", methods=["POST"])
    def file_logout():
        session.pop("file_user", None)
        return jsonify({"ok": True})

    @app.route("/file/app", methods=["GET"])
    def file_app_page():
        gate = _require_login()
        if gate:
            return gate
        user = session.get("file_user")
        if user.get("is_new"):
            return redirect("/file/change-password")
        return render_template("file_server/app.html", title="나의 파일 서버")

    @app.route("/file/change-password", methods=["GET"])
    def file_change_password_page():
        gate = _require_login()
        if gate:
            return gate
        return render_template("file_server/change_password.html", title="나의 파일 서버")

    # ============================================================
    # 파일 서버 API - Auth
    # ============================================================
    @app.route("/file/api/login", methods=["POST"])
    def file_api_login():
        data = request.get_json(silent=True) or {}
        username = (data.get("id") or "").strip()
        password = (data.get("pw") or "").strip()
        if not username or not password:
            return jsonify({"ok": False, "message": "id/pw를 입력해주세요."}), 400

        with _db() as conn:
            row = conn.execute(
                "SELECT * FROM file_users WHERE username = ?",
                (username,)
            ).fetchone()
            if not row:
                return jsonify({"ok": False, "message": "아이디 또는 비밀번호가 틀렸습니다."}), 401
            if int(row["locked"]) == 1:
                return jsonify({"ok": False, "message": "잠긴 계정입니다."}), 403
            if not check_password_hash(row["password_hash"], password):
                return jsonify({"ok": False, "message": "아이디 또는 비밀번호가 틀렸습니다."}), 401

            session["file_user"] = {
                "username": row["username"],
                "is_admin": bool(row["is_admin"]),
                "is_new": bool(row["is_new"]),
            }
        return jsonify({"ok": True, "is_new": session["file_user"]["is_new"]})

    @app.route("/file/api/change-password", methods=["POST"])
    def file_api_change_password():
        gate = _require_login()
        if gate:
            return jsonify({"ok": False, "message": "로그인이 필요합니다."}), 401
        data = request.get_json(silent=True) or {}
        old_pw = (data.get("old_pw") or "").strip()
        new_pw = (data.get("new_pw") or "").strip()
        if len(new_pw) < 4:
            return jsonify({"ok": False, "message": "새 비밀번호는 4자리 이상으로 설정해주세요."}), 400

        username = session["file_user"]["username"]
        with _db() as conn:
            row = conn.execute("SELECT * FROM file_users WHERE username = ?", (username,)).fetchone()
            if not row:
                return jsonify({"ok": False, "message": "사용자를 찾을 수 없습니다."}), 404
            if not check_password_hash(row["password_hash"], old_pw):
                return jsonify({"ok": False, "message": "기존 비밀번호가 일치하지 않습니다."}), 401

            conn.execute(
                "UPDATE file_users SET password_hash = ?, is_new = 0 WHERE username = ?",
                (generate_password_hash(new_pw), username)
            )
            conn.commit()

        session["file_user"]["is_new"] = False
        return jsonify({"ok": True})

    @app.route("/file/api/me", methods=["GET"])
    def file_api_me():
        gate = _require_login()
        if gate:
            return jsonify({"ok": False, "message": "로그인이 필요합니다."}), 401
        return jsonify({"ok": True, "user": session["file_user"]})

    # ============================================================
    # 파일 서버 API - Categories
    # ============================================================
    @app.route("/file/api/categories", methods=["GET"])
    def file_api_list_categories():
        gate = _require_login()
        if gate:
            return jsonify({"ok": False, "message": "로그인이 필요합니다."}), 401
        with _db() as conn:
            rows = conn.execute(
                "SELECT category_index, name, created_by, created_at FROM file_categories ORDER BY name ASC"
            ).fetchall()
        return jsonify({"ok": True, "items": [dict(r) for r in rows]})

    @app.route("/file/api/categories", methods=["POST"])
    def file_api_create_category():
        gate = _require_login()
        if gate:
            return jsonify({"ok": False, "message": "로그인이 필요합니다."}), 401
        data = request.get_json(silent=True) or {}
        name = (data.get("name") or "").strip()
        if not name:
            return jsonify({"ok": False, "message": "카테고리 이름을 입력해주세요."}), 400
        username = session["file_user"]["username"]
        with _db() as conn:
            try:
                conn.execute(
                    "INSERT INTO file_categories (name, created_by) VALUES (?, ?)",
                    (name, username)
                )
                conn.commit()
            except sqlite3.IntegrityError:
                return jsonify({"ok": False, "message": "이미 존재하는 카테고리입니다."}), 409
        return jsonify({"ok": True})

    # ============================================================
    # 파일 서버 API - Files
    # ============================================================
    @app.route("/file/api/files", methods=["GET"])
    def file_api_list_files():
        gate = _require_login()
        if gate:
            return jsonify({"ok": False, "message": "로그인이 필요합니다."}), 401
        category_index = request.args.get("category_index")
        params = []
        where = "WHERE is_deleted = 0"
        if category_index:
            where += " AND category_index = ?"
            params.append(category_index)
        with _db() as conn:
            rows = conn.execute(
                f"""
                SELECT file_index, category_index, original_name, creator, created_at,
                       size_bytes, download_count
                FROM file_files
                {where}
                ORDER BY created_at DESC
                """,
                tuple(params)
            ).fetchall()
        return jsonify({"ok": True, "items": [dict(r) for r in rows]})

    @app.route("/file/api/files/upload", methods=["POST"])
    def file_api_upload():
        gate = _require_login()
        if gate:
            return jsonify({"ok": False, "message": "로그인이 필요합니다."}), 401

        if "file" not in request.files:
            return jsonify({"ok": False, "message": "파일이 없습니다."}), 400
        f = request.files["file"]
        if not f.filename:
            return jsonify({"ok": False, "message": "파일 이름이 없습니다."}), 400

        category_index = request.form.get("category_index")
        stored_name = f"{uuid.uuid4().hex}_{os.path.basename(f.filename)}"
        save_path = os.path.join(UPLOAD_DIR, stored_name)
        f.save(save_path)
        size_bytes = os.path.getsize(save_path)

        username = session["file_user"]["username"]
        with _db() as conn:
            conn.execute(
                """
                INSERT INTO file_files (category_index, original_name, stored_name, creator, size_bytes)
                VALUES (?, ?, ?, ?, ?)
                """,
                (category_index if category_index else None, os.path.basename(f.filename), stored_name, username, size_bytes)
            )
            conn.commit()
        return jsonify({"ok": True})

    @app.route("/file/api/files/<int:file_index>/download", methods=["GET"])
    def file_api_download(file_index: int):
        gate = _require_login()
        if gate:
            return redirect("/file")
        with _db() as conn:
            row = conn.execute(
                "SELECT * FROM file_files WHERE file_index = ? AND is_deleted = 0",
                (file_index,)
            ).fetchone()
            if not row:
                abort(404)
            conn.execute(
                "UPDATE file_files SET download_count = download_count + 1 WHERE file_index = ?",
                (file_index,)
            )
            conn.commit()

        path = os.path.join(UPLOAD_DIR, row["stored_name"])
        if not os.path.exists(path):
            abort(404)
        return send_file(path, as_attachment=True, download_name=row["original_name"])

    @app.route("/file/api/files/<int:file_index>", methods=["DELETE"])
    def file_api_delete(file_index: int):
        gate = _require_login()
        if gate:
            return jsonify({"ok": False, "message": "로그인이 필요합니다."}), 401
        with _db() as conn:
            conn.execute(
                "UPDATE file_files SET is_deleted = 1 WHERE file_index = ?",
                (file_index,)
            )
            conn.commit()
        return jsonify({"ok": True})
