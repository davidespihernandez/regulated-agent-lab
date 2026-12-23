"""The coordinator as an Astro agent. The loop itself is core/bus/coordinator.py, the same code the local scripts run.

What this adapter adds: it maps an Astro chat message to `coordinator.ask(...)`:
  * session id  = user_id + conversation_id, so memory is scoped to the person AND the conversation (step 23);
  * role        = the AGENT_ROLE input; optionally overridden by "as <role>: ..." when DEMO_ROLE_PREFIX=1;
  * "trace: <question>" returns the coordinator's steps after the answer (the Kafka messages are in `docker logs`).
"""
import asyncio
import logging
import os
import re
import time

from astropods_adapter_core import serve

from core import roles
from core.bus import coordinator, kafka

MODEL = os.environ.get("LAB_MODEL", "gpt-oss:20b")
ROLE = os.environ.get("AGENT_ROLE") or None
DEMO = os.environ.get("DEMO_ROLE_PREFIX") == "1"
roles.check(ROLE)  # a typo in the role must stop the agent at start, not pass as "no restriction"

logging.basicConfig(level=logging.INFO, format="%(message)s")
log = logging.getLogger("fhir-bus")
if DEMO:
    log.warning("DEMO_ROLE_PREFIX=1: the caller can choose the role. NOT SECURE. Local demos only.")
if ROLE is None:
    log.warning("AGENT_ROLE is empty: requests are NOT restricted by role.")

_ready = False


async def _wait_for_bus() -> None:
    global _ready
    start = time.time()
    while not _ready:
        try:
            await kafka.ensure_topics()
            _ready = True
        except Exception:  # noqa: BLE001 - the broker is still starting
            if time.time() - start > 120:
                raise
            await asyncio.sleep(3)


class BusAdapter:
    name = "david-espi-fhir-bus"

    async def stream(self, prompt, hooks, options):
        try:
            hooks.on_status_update({"status": "THINKING"})
            text = prompt.strip()
            role = ROLE
            show_trace = False
            if text.lower().startswith("trace:"):
                show_trace, text = True, text.split(":", 1)[1].strip()
            if DEMO and (m := re.match(r"as\s+(\w+)\s*:\s*(.+)", text, re.S | re.I)):
                role, text = m.group(1).lower(), m.group(2).strip()
            roles.check(role)
            await _wait_for_bus()
            steps: list[str] = []
            result = await coordinator.ask(
                text, session_id=f"{options.user_id}:{options.conversation_id}", model=MODEL,
                emit=lambda s: (steps.append(s), log.info("  coordinator: %s", s)), role=role)
            log.info("conversation=%s role=%s plan=%s", options.conversation_id, role, result.get("plan_source"))
            answer = result["answer"]
            if show_trace:
                answer += "\n\n--- trace (role=%s) ---\n%s" % (role, "\n".join(steps))
            hooks.on_chunk(answer)
            hooks.on_finish()
        except Exception as e:  # on_finish must not follow on_error
            log.exception("coordinator failed")
            hooks.on_error(e)

    def get_config(self) -> dict:
        # The platform reads each tool as a dict; a bare string crashes serve().
        return {"system_prompt": "Coordinator: asks the policy specialist first, then the data specialist, then merges.",
                "models": [MODEL], "tools": []}


serve(BusAdapter())
