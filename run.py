"""EdgeTrack Blackjack 로컬 서버 실행 진입점."""

from __future__ import annotations

import os
import uvicorn


def main() -> None:
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    print(f"[EdgeTrack Blackjack] 로컬 서버 시작: http://{host}:{port}")
    uvicorn.run("app.main:app", host=host, port=port, reload=True)


if __name__ == "__main__":
    main()
