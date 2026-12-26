import os,asyncio,httpx
from evals.checks import judge
async def main():
    os.environ["PULSE_OPENAI_BASE_URL"]=os.environ["OLLAMA_HOST"]+"/v1"
    os.environ["PULSE_OPENAI_MODEL"]=os.environ["OLLAMA_MODEL"]
    os.environ["OLLAMA_HOST"]="http://127.0.0.1:1"
    async with httpx.AsyncClient(timeout=90,trust_env=False) as c:
        result=await judge(c,dict(user_intent="Check order 71",tool_name="order.lookup",args={"id":71},tool_output={"status":"shipped"}))
        assert result is not None, "Fallback did not return a valid verdict"
        print(result.model_dump())
asyncio.run(main())
