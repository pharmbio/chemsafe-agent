# CHESS (Chemical Safety System) - An AI Agent for Chemical Safety

## Overview

Chemical safety assessment requires reasoning over heterogeneous data (molecular structures, regulatory Standard Operating Procedures (SOPs), toxicological endpoints, and scientific literature) while keeping every safety-relevant decision traceable to an authoritative source. CHESS is a **multi-agent system** that autonomously plans, executes, and summarizes chemical safety workflows under **human-in-the-loop supervision**. It combines a LangGraph orchestration graph, a restricted Python execution environment, retrieval-augmented access to professional SOPs, and a library of domain skills (cheminformatics, database traversal, weight-of-evidence reasoning) so that any chemical, threshold, or exposure decision is grounded in a verifiable source or explicitly flagged as unverified.

<div align="center">
  <img src="images/agent_illustration.png" width="700">
</div>

### Core Agent Architecture

- **Task Classifier**: An LLM routes each request into `simple`, `complex`, or `meta_query`, choosing the appropriate execution path.
- **Planning Agent**: Decomposes complex tasks into a step-by-step plan, drawing on the relevant SOPs and skills before any execution begins.
- **Human Approval (Human-in-the-Loop)**: Plans are never auto-approved — the graph pauses for plan review and only proceeds once the user's free-text feedback is judged as an approval.
- **Execute Agent (CodeAct)**: A ReAct agent that carries out the work by writing and running code, reading files, and loading domain skills on demand.
- **Summary Agent**: Synthesizes results into a grounded, source-attributed report.
- **Critics Agent** *(under development)*: Will review the Execute Agent's intermediate work and provide corrective feedback in a critique loop before results are summarized.

### Tool Surface & Skills

- **`python_executor`**: Code runs through a custom **restricted interpreter**, with only an allow-listed set of imports (RDKit, pandas, admet-ai, DeepChem, requests, and the repo's own modules).
- **`read_files`**: Reads repo files, skill playbooks, and scoped artifacts, all behind a strict path sandbox.

**Domain Skills** are markdown playbooks (plus additional scripts/references) the agent loads on demand. They draw on the following resources:

| Category | Resources |
| --- | --- |
| **Databases** | ECHA, PubChem, NIOSH, OPCW |
| **Guidelines** | ECHA, NIH, UN,  |
| **Predictive models** | [Models](https://github.com/pharmbio/ths-models/) from MISTRA's tool box and ADMET-AI |
| **Cheminformatics tools** | RDKit |


## Quick Start

### Prerequisites
- [Docker Desktop](https://www.docker.com/products/docker-desktop/)
- An API key for [SciLifeLab's Open LLM service](https://openllm.scilifelab.se/). Every model CHESS uses — the agents, the approval judge and the guideline index's embeddings — is an open-weight model served there, so this is the only model credential it needs.
- A [Supabase](https://supabase.com/) project: used as the PostgreSQL backend for LangGraph checkpointing and user authentication (copy its connection string). (Optional) We also have a [self-hosted template for Supabase](https://github.com/DinhLongHuynh/Supabase-template/) if you need one.
- The prebuilt **persistence/ folder**: it will be downloaded separately (see step 2 below)
- (Optional) LangSmith account for tracing from [smith.langchain.com](https://smith.langchain.com/)

### Initial Setup

```bash
# 1. Clone repository
git clone https://github.com/your-username/chemsafe-agent.git
cd chemsafe-agent

# 2. Download the prebuilt persistence/ folder and place it under chemsafe-agent/
#    Download persistence.zip (~6 GB, including guidelines vector store and pre-trained ML models) from Google Drive:
#      https://drive.google.com/file/d/1HhR4219yOWGp3CoyuB8wROLXUAORPJFA/view?usp=share_link
#    Then unzip it and put it under chemsafe-agent/, for example:
unzip ~/Downloads/persistence.zip -d ./

# 3. Create a .env file with the required credentials
## Mandatory: SciLifeLab Open LLM service key
echo "OPENLLM_API_KEY=your-openllm-api-key-here" > .env

## Mandatory: Supabase PostgreSQL connection string
echo "DATABASE_URL=postgresql://postgres:[your-password]@[your-project].supabase.co:5432/postgres" >> .env

## Optional: LangSmith tracing
echo "LANGSMITH_TRACING=true" >> .env
echo "LANGSMITH_ENDPOINT=https://api.smith.langchain.com" >> .env
echo "LANGSMITH_API_KEY=your-langsmith-api-key-here" >> .env
echo "LANGSMITH_PROJECT=chemsafe-agent" >> .env

# 4. Build the Docker image
docker build --platform linux/amd64 -t chemsafeagent:trial .

# 5. Run the container (passing your .env)
docker run --rm -it --env-file .env -p 7860:7860 chemsafeagent:trial
```

Open [http://localhost:7860](http://localhost:7860). The web UI and API are served by the same container.

### Daily Usage

```bash
# Start the application (after initial setup)
docker run --rm -it --env-file .env -p 7860:7860 chemsafeagent:trial

# Stop the application
# Press Ctrl+C in the terminal running the container
```

### Models

Every chat, vision and embedding call goes to SciLifeLab's Open LLM service, an
OpenAI-*compatible* Chat Completions endpoint in front of open-weight models. There is
no OpenAI account behind CHESS: `langchain-openai` is still the client, and `openai` is
still a dependency, because that is the SDK the endpoint speaks.

Only the key lives in `.env`. The base URL, the model ids and the temperature are
constants in `app/config.py`, so there is one place to look and nothing in `.env` that
can silently shadow it. Each role falls back to `OPENLLM_MODEL` and takes an environment
variable of its own to override it — `PLANNING_MODEL`, `EXECUTE_MODEL`, `SUMMARY_MODEL`,
`CRITIC_MODEL`, `APPROVAL_JUDGE_MODEL`, `CONTEXT_SUMMARY_MODEL`, `TASK_CLASSIFIER_MODEL`,
`FIGURE_CHECK_MODEL` — which is how one role is moved onto another served model. Two
settings that are not obvious:

- `OPENLLM_EXTRA_BODY` is passed to the serving stack untouched. Its default turns
  Qwen3's thinking mode off; left on, the `<think>` block arrives as ordinary content
  and lands in the transcript, in the plan you approve and in the report. It is a vLLM
  chat-template argument and not universal — Mistral models reject it, and need
  `OPENLLM_EXTRA_BODY={}`.
- `TOOL_REPEAT_LIMIT` (default 3) is how many identical consecutive tool calls an agent
  may make before the next one is refused instead of run. A model that re-sends one
  deterministic call cannot learn anything new from the answer, so without this it does
  so until the recursion limit ends the run with nothing recorded. `0` disables it.

### The guideline index

`sop_search` reads a prebuilt index under `persistence/memory/sop_documents/`: a BM25
corpus over the guideline passages, and Chroma vectors over chunks of them. Only the
vectors depend on the embedding model, and they mean nothing to any other one, so
changing `SOP_EMBEDDING_MODEL` in `app/config.py` is a re-index rather than a restart:

```bash
python -m backend.utils.sop_rag.sop_reindex            # both retrieval modes
python -m backend.utils.sop_rag.sop_reindex --dry-run  # say what it would do
```

It re-embeds the existing chunks rather than re-reading the PDFs, so retrieval cannot
shift for any reason other than the model, and it is resumable. Both the Chroma
directory and the collection name carry the model id, so a model the index was not built
with fails loudly instead of returning nonsense, and the superseded index can be kept
alongside the new one as a rollback until the new one is verified. Restart the app
afterwards.

### LangSmith Setup (Optional)
1. Create an account at [smith.langchain.com](https://smith.langchain.com/)
2. Get your API key from the settings page
3. Add the `LANGSMITH_*` variables to your `.env` file as shown above
4. Rebuild/restart the container to apply the changes

## Project Structure
```
chemsafe-agent/
├── app/            # Web UI (static pages), JSON/event-stream API, run driver
├── core/           # Agent graph, prompts, tools, and domain skills
├── backend/        # Persistence, path sandbox, auth, and SOP RAG
├── persistence/    # Scoped data, results, and memory roots
├── images/         # Diagrams and logos
├── Dockerfile      # Self-contained build (pre-caches the RAG embedding model)
├── requirements.txt
└── main.py         # Entry point (launches the web app)
```
