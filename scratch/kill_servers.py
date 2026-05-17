import os
import signal
import subprocess

def kill_processes(pattern):
    try:
        p = subprocess.Popen(['pgrep', '-f', pattern], stdout=subprocess.PIPE)
        out, _ = p.communicate()
        pids = out.decode().split()
        for pid in pids:
            if pid:
                print(f"Killing PID {pid} matching {pattern}")
                os.kill(int(pid), signal.SIGKILL)
    except Exception as e:
        print(f"Error: {e}")

kill_processes("LineBot/app.py")
kill_processes("voiceMeeting/server.py")
