from .contracts import Tool, Rejected


class Registry:
    def __init__(self, tools: list[Tool]):
        self._tools = {t.name: t for t in tools}
        if len(self._tools) != len(tools):
            raise ValueError("Duplicate tool name")

    def resolve(self, name: str, permissions: frozenset[str]) -> Tool:
        tool = self._tools.get(name)
        if tool is None or tool.permission not in permissions:
            raise Rejected("工具不可用，请从本轮授权列表选择。")
        return tool

    def schemas(self, permissions: frozenset[str]) -> list[dict]:
        return [
            dict(
                type="function",
                name=t.name,
                description=t.description,
                parameters=t.arguments.model_json_schema(),
                strict=True,
            )
            for t in self._tools.values()
            if t.permission in permissions
        ]
