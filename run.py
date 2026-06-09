import os
import socket

import uvicorn


def _get_local_ip() -> str:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


def main() -> None:
    app_module = os.getenv("APP_MODULE", "app:app")
    host = os.getenv("HOST", "0.0.0.0")
    port = int(os.getenv("PORT", "5173"))
    reload_enabled = os.getenv("RELOAD", "0").lower() in {"1", "true", "yes"}

    print("Serving frontend + backend from FastAPI app")
    print(f"App module: {app_module}")
    print(f"Reload: {'on' if reload_enabled else 'off'}")
    if host == "0.0.0.0":
        local_ip = _get_local_ip()
        print(f"Open (local): http://127.0.0.1:{port}")
        print(f"Open (network): http://{local_ip}:{port}")
    else:
        print(f"Open: http://{host}:{port}")

    uvicorn.run(app_module, host=host, port=port, reload=reload_enabled)


if __name__ == "__main__":
    main()
