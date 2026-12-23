"""The lab's FHIR agent, as an Astro blueprint.

The agent loop is NOT written here. It is core/agent.py, the same code the local scripts and the evals
run; this file only adapts it to Astro's contract: receive a message, send text back.

Configuration comes from env vars declared as `inputs` in astropods.yml:
  OLLAMA_URL    where the model runs (the host's Ollama, seen from inside Docker)
  LAB_MODEL     which model answers
  LAB_TOOLSET   which tools the model gets ("v1" = spec search on pgvector + fhir_search)
  FHIR_URL      the FHIR server the tools query
Diagnostic messages: `diag` (infrastructure report) and `retrieve: <query>` (top chunks from the RAG store).
"""
import asyncio
import logging
import os

from astropods_adapter_core import serve

from agent import diagnostics
from core import agent as lab_agent  # core/agent.py: the loop (the folder `agent/` here is this Astro package)
from core import tools as lab_tools

MODEL = os.environ.get("LAB_MODEL", "gpt-oss:20b")

# Conversation memory (step 23). Astro stores the chat, but hands the agent only the CURRENT message. The agent keeps
# the earlier turns itself, per conversation_id. When Astro decides the agent's version has drifted (an edited or
# branched conversation) it sends `options.history`, and that REPLACES what we hold for the conversation.
# This lives in the process: a restart forgets it unless Astro resends the history. Nothing is written to disk.
MEMORY: dict[str, list[dict]] = {}
MAX_TURNS = 6        # the model sees at most this many earlier user/assistant pairs
MAX_CHARS = 1500     # each earlier message is cut to this length, to protect the context window
TOOLSET = os.environ.get("LAB_TOOLSET", "v1-data")

logging.basicConfig(level=logging.INFO, format="%(message)s")
log = logging.getLogger("fhir-agent")


class FhirAgentAdapter:
    name = "david-espi-fhir-agent"

    async def stream(self, prompt, hooks, options):
        text = prompt.strip()
        if text.lower() == "diag":
            hooks.on_chunk(diagnostics.report())
            hooks.on_finish()
            return
        if text.lower().startswith("retrieve:"):  # diagnostic: what does the retriever return for this query?
            hooks.on_chunk(await asyncio.to_thread(diagnostics.retrieve, text.split(":", 1)[1].strip()))
            hooks.on_finish()
            return
        try:
            hooks.on_status_update({"status": "THINKING"})
            cid = options.conversation_id
            if options.history is not None:  # Astro says our memory of this conversation is out of date
                MEMORY[cid] = [{"role": m.role, "content": m.content} for m in options.history.messages]
            earlier = MEMORY.get(cid, [])
            prior = [{"role": m["role"], "content": m["content"][:MAX_CHARS]} for m in earlier[-2 * MAX_TURNS:]]
            log.info("conversation=%s astro_sent_history=%s earlier_turns_in_memory=%d used=%d", cid,
                     "no" if options.history is None else f"{len(options.history.messages)} messages, "
                     f"complete={options.history.is_complete}", len(earlier) // 2, len(prior) // 2)
            # The loop is plain blocking code (urllib), so run it in a thread and keep the event loop free.
            result = await asyncio.to_thread(lab_agent.run, text, MODEL, verbose=False, toolset=TOOLSET, history=prior)
            MEMORY[cid] = earlier + [{"role": "user", "content": text}, {"role": "assistant", "content": result.answer}]
            # Container logs are the audit trail for now: which tools the model called, with what.
            log.info("conversation=%s status=%s model_calls=%d tokens=%d+%d",
                     options.conversation_id, result.status, result.model_calls,
                     result.prompt_tokens, result.generated_tokens)
            for step in result.steps:
                log.info("  tool=%s args=%s", step.tool, step.arguments)
            hooks.on_chunk(result.answer)
            hooks.on_finish()
        except Exception as e:  # on_finish must not follow on_error
            log.exception("agent failed")
            hooks.on_error(e)

    def get_config(self) -> dict:
        # The platform reads each tool as a dict (name, description, type); a bare string crashes serve().
        return {
            "supports_history": True,  # tells Astro it may resend the conversation when ours has drifted (step 23)
            "system_prompt": lab_agent.PROMPTS[TOOLSET],
            "models": [MODEL],
            "tools": [
                {"name": t["function"]["name"], "description": t["function"]["description"], "type": "function"}
                for t in lab_tools.TOOLSETS[TOOLSET][1]
            ],
        }


serve(FhirAgentAdapter())
