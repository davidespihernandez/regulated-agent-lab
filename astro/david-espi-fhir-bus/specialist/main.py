"""Entry point of a specialist container: wait for the broker, then run the specialist loop from core/bus."""
import asyncio
import os
import time

from core import llm
from core.bus import kafka
from core.bus.specialist import run_specialist

NAME = os.environ["SPECIALIST"]  # fixed when the image is built (see astropods.yml: build.args)


async def main() -> None:
    # No start order and no restart policy: wait for Redpanda ourselves, and create the topics (it does not).
    start = time.time()
    while True:
        try:
            await kafka.ensure_topics()
            break
        except Exception as e:  # noqa: BLE001 - any connection error means "not ready yet"
            if time.time() - start > 180:
                raise SystemExit(f"[{NAME}] broker not reachable after 180 s: {e}") from e
            await asyncio.sleep(3)
    # Names only, never values: which settings did Astro hand to this container?
    print(f"[{NAME}] ready after {time.time() - start:.0f}s | model={llm.DEFAULT_MODEL} | ollama={llm.OLLAMA_URL} | "
          f"POSTGRES_* present: {sorted(k for k in os.environ if k.startswith('POSTGRES'))} | "
          f"KNOWLEDGE_* present: {sorted(k for k in os.environ if k.startswith('KNOWLEDGE'))}", flush=True)
    await run_specialist(NAME, llm.DEFAULT_MODEL)


asyncio.run(main())
