import os
from pathlib import Path
import socket
import subprocess
import sys

import pytest

pytestmark=pytest.mark.skipif(os.name!='nt',reason='Native Windows launcher contract')
SCRIPT=Path(__file__).resolve().parents[1]/'scripts/start_windows.ps1'


def launch(*args):
    return subprocess.run(['powershell.exe','-NoProfile','-ExecutionPolicy','Bypass','-File',str(SCRIPT),*args],
                          capture_output=True,timeout=20)


def test_missing_python_fails_with_actionable_message(tmp_path):
    result=launch('-PythonPath',str(tmp_path/'missing.exe'))
    assert result.returncode!=0
    assert b'Python environment not found' in result.stderr


def test_occupied_port_does_not_start_or_reuse_other_service():
    with socket.socket() as listener:
        listener.bind(('127.0.0.1',0));listener.listen()
        port=listener.getsockname()[1]
        result=launch('-PythonPath',sys.executable,'-Port',str(port))
        assert result.returncode!=0
        assert f'Local port {port} is unavailable'.encode() in result.stderr
        assert b'Application startup complete' not in result.stdout


def test_invalid_port_is_rejected_before_startup():
    result=launch('-PythonPath',sys.executable,'-Port','80')
    assert result.returncode!=0
    assert b'Uvicorn running' not in result.stdout+result.stderr
