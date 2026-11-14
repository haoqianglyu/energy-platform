"""现场能效 agent（自研轻量版）：OpenAI 兼容 Chat Completions + tool calling 循环，工具全部只读、经平台 HTTP API 取数。

模块：
- config   读 config/agent.yaml（模型 / 平台 / 循环限额 / 计算类工具的站点参数）
- llm      模型客户端（OpenAI 兼容接口，默认百炼 qwen-plus；换模型 / 接中转只改 base_url）
- loop     核心循环：轮数上限、单工具超时、错误回填、参数校验、旧工具结果截断、整体超时
- schema   参数 JSON Schema 校验（只实现用到的子集，不引第三方依赖）
- tools/   工具注册表 + 平台取数工具 + 计算类工具；控制类工具必须经安全检查（本期一个都没有）
- prompts  系统提示词
- cli      python -m newco.agent ask "…" / chat
"""
