import asyncio
import json
import os
import sys
from .service import runtime, Ask


async def query():
    async with runtime() as service:
        print(
            json.dumps(
                await service.ask(Ask(question=" ".join(sys.argv[1:]))),
                ensure_ascii=False,
                indent=2,
            )
        )


if __name__ == "__main__":
    if len(sys.argv) > 1:
        asyncio.run(query())
    else:
        import uvicorn

        uvicorn.run(
            "askdata.api:app",
            host=os.getenv("HOST", "127.0.0.1"),
            port=int(os.getenv("PORT", "47321")),
            access_log=False,
            proxy_headers=False,
        )
