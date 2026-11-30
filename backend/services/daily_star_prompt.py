"""仅替换当前生成路径允许的变量，不执行模板表达式。"""

import json
import re

VARIABLES = {
    "public": {"date", "sign", "sky", "rules", "persona", "constraints", "colors", "fields"},
    "personal": {"topic", "persona", "constraints"},
}
TOKEN = re.compile(r"\{\{([^{}]+)\}\}|\{([^{}]+)\}")


def placeholders(prompt):
    return {m[1] or m[2] for m in TOKEN.finditer(prompt)}


def render(prompt, values):
    def fill(match):
        key = match[1] or match[2]
        value = values.get(key, "")
        return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)

    return TOKEN.sub(fill, prompt)
