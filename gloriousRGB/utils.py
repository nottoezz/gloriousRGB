import os, socket, subprocess, shlex, time

def is_port_listening(host: str, port: int, timeout: float = 0.2) -> bool:
    # tiny helper so we can quickly see if openrgb is alive
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except Exception:
        return False

def try_launch_openrgb_server(cmd: str) -> tuple[bool, str]:
    """
    Attempt to spawn OpenRGB server headless/minimized.
    Returns (success, message).
    """
    # keeps the app from hanging by fire-and-forget launching the binary
    try:
        # expand ~ and split the command
        cmd_expanded = os.path.expanduser(cmd)
        args = shlex.split(cmd_expanded)
        # spawn detached to avoid blocking the ui
        subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        # give it a moment to bind the sdk port
        for _ in range(20):
            time.sleep(0.25)
            if is_port_listening("127.0.0.1", 6742):
                return True, "OpenRGB SDK server started"
        return False, "Launched command, but SDK port not listening"
    except FileNotFoundError:
        return False, "OpenRGB executable not found"
    except Exception as e:
        return False, f"Failed to launch OpenRGB: {e}"
