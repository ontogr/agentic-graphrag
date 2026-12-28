# Score agrag on your own questions

`score_agrag.py` ingests a folder of documents into an embedded Relate graph, answers each question with the agrag agent, and scores the answers with DeepEval. The agent and the judge call a model. If `LLM_*` settings are also set, ingestion calls that model to compare similar names. The graph runs on your machine, so no database server is needed.

## Prerequisites

1. Install the extras and the `examples` group:

   ```bash
   uv sync --extra extract --extra agents --extra docling --group examples
   ```

2. Set the agent model in `.env`. The agent reads these values:

   ```text
   AGENT_LLM_BASE_URL=https://your-endpoint.example.com/v1
   AGENT_LLM_API_KEY=your-api-key
   AGENT_LLM_MODEL_NAME=your-model-name
   ```

3. Set the judge model in `.env`. DeepEval reads these values for the judge:

   ```text
   LOCAL_MODEL_BASE_URL=https://your-judge-endpoint.example.com/v1
   LOCAL_MODEL_API_KEY=your-judge-api-key
   LOCAL_MODEL_NAME=your-judge-model-name
   ```

Use a judge model other than the model that answers. A model that grades its own answers gives scores that are too high.

`LocalModel` always sends a temperature. The default is 0. If your judge endpoint refuses the parameter, replace `LocalModel()` in `score_agrag.py` with another DeepEval model class that your endpoint accepts.

## Run

```bash
uv run python examples/eval/score_agrag.py --dataset path/to/your/folder
```

Your folder must have this layout:

```text
your-folder/
  documents/        PDF, DOCX, Markdown or text files
  questions.jsonl   one JSON object per line: {"question": "...", "answer": "..."}
```

The script saves the graph in the `.agrag` folder, as the quickstart does. Set `RELATE_GRAPH_DIR` to keep the graph somewhere else. Use a graph that holds only the documents of your dataset.

## Read the scores

The script runs two evaluations. The first scores every answer. The second scores only the answers that cite evidence with valid citations.

| Metric | What a low score means |
| --- | --- |
| `Correctness` | The answer disagrees with your reference answer. The judge uses five steps: contradictions, omissions, extra detail, numbers after rounding and unit conversion, and wording. |
| `Faithfulness` | The answer contradicts the evidence that the agent read. |
| `Contextual Recall` | The evidence that the agent read does not cover your reference answer. |
| `Citation Faithfulness` | A `[N]` marker in the answer points to a document that does not support the claim it is attached to. This metric gives 1 or 0 for the whole answer. |

The script does not report context precision. The agent's tool replies come in the order of the calls, so they carry no ranking.

A question gets a citation case only when the agent cites sources and no citation is invalid. A cited number stands for one document version, so passages of the same version are joined under one number.

## Privacy and cost

The judge endpoint receives the questions, the answers, and the text that the agent read. Send these only to a model endpoint that you trust.

DeepEval sends anonymous usage events unless you set `DEEPEVAL_TELEMETRY_OPT_OUT=1`.

The agent makes several LLM calls for each question, and each metric makes judge calls. Start with a few questions. The cost grows with the number of questions.
