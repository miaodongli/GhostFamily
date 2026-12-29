"""用用户会点击的 GUI 启动器打开离线成品。测试只访问自身随机端口。"""
import http.client
import json
import os
from pathlib import Path
import queue
import re
import runpy
import subprocess
import sys
import tempfile
import threading


def verify(archive, binary, target):
    env = {"HOME": str(target), "TEMP": str(target), "TMP": str(target), "TMPDIR": str(target)}
    if os.name == "nt":
        root = os.environ["SystemRoot"]
        env.update(SystemRoot=root, COMSPEC=root + r"\System32\cmd.exe", PATH=root + r"\System32",
                   USERPROFILE=str(target))
    else:
        env["PATH"] = "/usr/bin:/bin"
    pending = queue.Queue()
    with subprocess.Popen([binary, "--test-stdio"], env=env, cwd=target,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            threading.Thread(target=lambda: pending.put(proc.stdout.readline()), daemon=True).start()
            line = pending.get(timeout=15).decode()
            match = re.search(r"http://127\.0\.0\.1:(\d+)(/[\da-f-]{36}/)", line)
            assert match and int(match.group(1)) != 6060
            port = int(match.group(1))
            origin = f"http://127.0.0.1:{port}"
            route = match.group(2)

            def send(method, path, *args):
                connection = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
                try:
                    connection.request(method, path, *args)
                    reply = connection.getresponse()
                    return reply.status, reply.read()
                finally:
                    connection.close()

            assert send("GET", "/")[0] == 400
            assert send("GET", route) == (200, (archive / "local.html").read_bytes())
            sample = target / "generated.vms"
            runpy.run_path(str(Path(__file__).with_name("synthetic.py")))["vamas"](sample)
            req = {"id": "f5fcf648-973c-4ef8-8b1c-39857ca89e49", "operation": "import",
                   "files": [sample.name], "params": {"payload": '{"cmd":"import"}'}}
            msg = (b'--ghost\r\nContent-Disposition: form-data; name="request"\r\n\r\n'
                   + json.dumps(req).encode() + b'\r\n--ghost\r\n'
                   b'Content-Disposition: form-data; name="input"; filename="generated.vms"\r\n'
                   b'Content-Type: application/octet-stream\r\n\r\n'
                   + sample.read_bytes() + b'\r\n--ghost--\r\n')
            headers = {"Origin": origin, "Content-Type": "multipart/form-data; boundary=ghost"}
            code, response = send("POST", route + "job", msg, headers)
            assert code == 200, code
            assert len(json.loads(json.loads(response)["payload"])["rows"][0]["raw"]["x"]) == 481
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=12)
            except subprocess.TimeoutExpired:
                proc.kill()
                raise
        assert proc.returncode == 0
    assert [p.name for p in target.iterdir()] == ["generated.vms"]
    print("PASS: native launcher, loopback GUI, bundled worker, synthetic VAMAS, clean exit")


if __name__ == "__main__":
    folder = Path(sys.argv[1]).resolve(strict=True)
    start = folder / ("ghostxps-gui.cmd" if os.name == "nt" else "ghostxps-gui")
    with tempfile.TemporaryDirectory(prefix="GUI 测试 ") as tmp:
        verify(folder, start, Path(tmp))
