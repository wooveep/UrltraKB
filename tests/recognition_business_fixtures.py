"""Scripted external model responses for the optional-recognition business chain."""

import json


def read_tool(name, arguments):
    return {
        "tool_calls": [
            {
                "index": 0,
                "id": "read-business-source",
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(arguments)},
            }
        ]
    }


def indexed_provider(headings, body):
    """Serve the requested JSON shapes, independently of stage order or prompt prose.

    The fixture recognizes schema keys and structured input envelopes. Assertions
    belong at the application's retained index, publication and Reader boundary.
    """

    def respond(request, index):
        messages = [m["content"] for m in request["messages"] if isinstance(m.get("content"), str)]
        prompt = "\n".join(messages)
        if "toc_detected" in prompt:
            content = {"toc_detected": "no"}
        elif "\nNode work:\n" in prompt:
            work = json.loads(prompt.split("\nNode work:\n", 1)[1])
            rows = []
            for node in work["nodes"]:
                row = {"id": node["id"]}
                if work["operation"] == "summary":
                    row["summary"] = "Pressure inspection instructions."
                elif work["operation"] == "start":
                    row["start_begin"] = "yes"
                else:
                    row.update(answer="yes", belongs_to_parent=True)
                rows.append(row)
            content = {"results": rows}
        elif '"structure"' in prompt and '"physical_index"' in prompt:
            content = [
                {"structure": str(n), "title": title, "physical_index": f"<physical_index_{page}>"}
                for n, (page, title) in enumerate(headings.items(), 1)
            ]
        elif original := next((m for m in messages if m.startswith("Original document: ")), None):
            window = json.loads(original.split("\n", 1)[1])
            content = {
                "description": "Pressure notice",
                "sections": [
                    {"id": section["id"], "parts": [{"kind": "prose", "text": body, "refs": []}]}
                    for section in window["output_sections"]
                ],
            }
        elif '"concepts"' in prompt and '"entities"' in prompt:
            content = {"concepts": [], "entities": []}
        elif '"answer"' in prompt:
            content = {"answer": "yes"}
        else:
            return {"content": "Pressure inspection instructions for three circuits."}
        return {"content": json.dumps(content)}

    return respond
