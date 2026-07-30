module.exports = {
  apps: [
    {
      name: "linebot",
      script: ".venv/bin/python",
      args: "app.py",
      cwd: "./LineBot",
      interpreter: "none",
      watch: false,
      autorestart: true,
      max_memory_restart: "500M",
      log_date_format: "YYYY-MM-DD HH:mm:ss Z",
      error_file: "logs/linebot-error.log",
      out_file: "logs/linebot-out.log"
    },
    {
      name: "voicemeeting",
      script: ".venv/bin/python",
      args: "server.py --host 0.0.0.0 --port 8091",
      cwd: "./voiceMeeting",
      interpreter: "none",
      watch: false,
      autorestart: true,
      max_memory_restart: "500M",
      log_date_format: "YYYY-MM-DD HH:mm:ss Z",
      error_file: "logs/voicemeeting-error.log",
      out_file: "logs/voicemeeting-out.log"
    },
    {
      name: "aitrading",
      script: ".venv/bin/python",
      args: "app.py",
      cwd: "./AiTrading",
      interpreter: "none",
      watch: false,
      autorestart: true,
      max_memory_restart: "800M",
      log_date_format: "YYYY-MM-DD HH:mm:ss Z",
      error_file: "logs/aitrading-error.log",
      out_file: "logs/aitrading-out.log",
      env: {
        FLASK_PORT: "5500",
        APP_BASE_PATH: "/ait",
        TRADING_LOG_DIR: "logs"
      }
    },
    {
      name: "ait-auth-guard",
      script: "/opt/homebrew/bin/python3",
      args: "security/ait_basic_auth_guard.py",
      cwd: ".",
      interpreter: "none",
      watch: false,
      autorestart: true,
      max_memory_restart: "120M",
      log_date_format: "YYYY-MM-DD HH:mm:ss Z",
      error_file: "logs/ait-auth-guard-error.log",
      out_file: "logs/ait-auth-guard-out.log",
      env: {
        AIT_AUTH_MAX_FAILURES: "3",
        AIT_AUTH_FINDTIME_SECONDS: "600",
        AIT_AUTH_BANTIME_SECONDS: "86400"
      }
    }
  ]
};
