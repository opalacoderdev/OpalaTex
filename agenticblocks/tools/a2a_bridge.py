import inspect
from typing import Any, Dict
from agenticblocks.core.block import Block

def inline_schema_refs(schema: Dict[str, Any]) -> Dict[str, Any]:
    """Replace local ``#/$defs/...`` references with the definitions they name.

    Pydantic puts every nested model of a tool's parameters under ``$defs`` and
    points at it with ``$ref``. Not every provider resolves references in a tool
    schema, and a model that cannot see a nested object's fields fills them in
    blind, so the parameters are sent self-contained. A schema without ``$defs``
    is returned unchanged. A recursive model cannot be inlined and is refused.
    """
    defs = schema.get("$defs") if isinstance(schema, dict) else None
    if not defs:
        return schema

    def resolve(node: Any, trail: tuple) -> Any:
        if isinstance(node, dict):
            ref = node.get("$ref")
            if isinstance(ref, str) and ref.startswith("#/$defs/"):
                name = ref[len("#/$defs/"):]
                if name in trail:
                    raise ValueError(f"Tool schema model '{name}' is recursive and cannot be inlined.")
                if name not in defs:
                    raise ValueError(f"Tool schema references an unknown definition '{name}'.")
                merged = {k: v for k, v in node.items() if k != "$ref"}
                return {**resolve(defs[name], trail + (name,)), **merged}
            return {k: resolve(v, trail) for k, v in node.items() if k != "$defs"}
        if isinstance(node, list):
            return [resolve(item, trail) for item in node]
        return node

    return resolve(schema, ())


def block_to_tool_schema(block: Block) -> Dict[str, Any]:
    """Generates an OpenAI-compatible function schema from a Block transparently."""
    
    # If it is a direct MCP Tool with a ready-made schema from the server:
    if getattr(block, "is_mcp_proxy", False):
        schema = block.raw_mcp_schema
    else:
        # Obtain dynamic Pydantic Schema representation for native Python Tools
        schema = inline_schema_refs(block.input_schema().model_json_schema())
        
    class_doc = inspect.getdoc(block.__class__)
    if class_doc and class_doc.startswith("Usage docs:"):
        class_doc = ""
        
    run_doc = inspect.getdoc(block.run)

    # FunctionBlock is only an adapter. Its class/run docstrings describe how
    # Python functions are wrapped and add no information about the callable
    # tool. Appending them to every schema bloats the prompt and distracts small
    # models from the actual tool contract stored in block.description.
    if block.__class__.__name__ == "FunctionBlock":
        class_doc = ""
        run_doc = ""
    
    doc_parts = []
    if getattr(block, "description", None):
        doc_parts.append(block.description)
    if class_doc:
        doc_parts.append(f"Details: {class_doc}")
    if run_doc:
        doc_parts.append(f"Instructions: {run_doc}")
        
    final_description = "\n\n".join(doc_parts).strip()
    if not final_description:
        final_description = f"Executes the block task: {block.name}"
    
    return {
        "type": "function",
        "function": {
            "name": block.name,
            "description": final_description,
            "parameters": schema
        }
    }
