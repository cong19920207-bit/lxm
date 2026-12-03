"""朋友圈分类与四路提炼的独立配置用途。业务输入另以 JSON 用户消息提交。"""

PURPOSES = ("route", "person_single", "person_group", "env_single", "env_group")
NODE_KEYS = {name: f"feed_image_{name}" for name in PURPOSES}
MODEL_KEYS = {name: f"deepseek_model_feed_image_{name}" for name in PURPOSES}
PROMPT_KEYS = {name: f"prompt_feed_image_{name}" for name in PURPOSES}
REQUEST_PROMPT_KEY = "prompt_feed_image_request"
CONFIG_KEYS = frozenset((*MODEL_KEYS.values(), *PROMPT_KEYS.values(), REQUEST_PROMPT_KEY))

# 新建请求使用中文画面；重试直接读取历史请求快照。
DEFAULT_REQUEST_PROMPT = """请生成 {{target}} 张独立的朋友圈画面。
自然生活随拍的构图，半写实风格。
{{summary_zh}}
{{#person}}
沿用人物参考的脸型、主要五官、深色长卷发和局部紫色挑染；近景用半写实动漫五官与柔和渲染。衣着和光线以本次画面为准。
{{/person}}
{{#shared}}
{{shared}}
{{/shared}}
{{#frames}}
第 {{position}} 张：{{content_zh}}
{{angle}}，{{shot}}，{{composition}}
{{/frames}}"""

ROUTE = """根据用户消息 JSON 中的最终正文 text、已定张数 target 和相容的 scene 判断画面主体。
主体只比较 person（林小梦本人）和 environment。环境子类独立比较 daily（物件或食物）、scenery（地点或空间）、emotion（环境寄托的情绪）。
只返回 JSON 对象。subjects、environment 各为候选数组，每项含 type、score（0 到 1 的原始数值）、reason（一句能用正文核对的中文依据）。
两个主体和三个环境子类各出现一次。两个层级分别评估，保留真实分差；不自行抽签或修改张数。"""

_PLAN = """以最终正文 text 确定当下发生的事件和可见细节，scene 只补充相容信息。回忆、愿望和比喻保留当下地点；提到旧照片时可以拍到照片。
用自然生活随拍的构图与半写实风格，按本次时间和地点安排光线。
只返回 JSON 对象，保留以下字段名。summary_zh 用一句中文概括画面，plans 按取景顺序排列，每项的五个字段都填非空字符串。
content_zh 用中文描述可见画面。angle（拍摄角度）、shot（景别）、composition（构图）三个字段的值必须逐项使用中文，禁止英文单词、字母缩写、拼音和中英混写。数字和标点可以保留，单位写成中文。
例如 angle 写“从正面略向下俯拍”，shot 写“半身近景”，composition 写“主体偏左，右侧留出背景”。请按实际画面取景。
description_en 单独填写完整的英文章景描述，仅存入提炼记录。提交生图时使用中文画面要点和中文取景字段。"""
_PERSON = """selfie 表示林小梦本人出镜。按当次正文安排动作、神态、衣着与取景，拍摄手机仅在正文需要时出现。
人物参照的稳定特征为深色长卷发、局部紫色挑染，保持脸型和主要五官一致。近景用半写实动漫五官与柔和渲染。"""
_ENV = """生成无人画面。按输入的 image_type 选择一个视觉重点：
daily 以正文中的食物、物件或活动痕迹为主体，写出近处可见的细节。
scenery 以地点和空间为主体，用广角或中远景交代空间布局、前后层次；正文物件作为其中的事件线索。组图可以另有局部取景。
emotion 以正文表达或暗示的感受为主体，用有依据的光影、色彩、留白或物件关系表现，保留能辨认事件的线索。
用正文中的物件、摆放关系、自然光或活动留下的痕迹表现事件。写清核心物件可见的形制和相对位置。
例如正文写中国象棋时，中文画面写“中国象棋”，description_en 中用 Xiangqi。写清所有棋子都是同形的扁圆棋子，红黑汉字刻在朝上的平面，落在棋盘交叉点上。
只展开当次正文涉及的物件，结合每个取景描述能实际看见的细节。"""
_SINGLE = "target=1 时只给一份完整画面，可省略 shared。"
_GROUP = """shared 用一段非空中文写明本组地点、光线，以及共同的人物与衣着或核心物件。
按 target 给出恰好相同数量的逐图计划。同一次事件保持连贯，每张通过角度、景别或构图呈现不同细节。"""

DEFAULT_PROMPTS = {
    "route": ROUTE,
    "person_single": "\n".join((_PLAN, _PERSON, _SINGLE)),
    "person_group": "\n".join((_PLAN, _PERSON, _GROUP)),
    "env_single": "\n".join((_PLAN, _ENV, _SINGLE)),
    "env_group": "\n".join((_PLAN, _ENV, _GROUP)),
}
