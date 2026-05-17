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
    }
  ]
};
