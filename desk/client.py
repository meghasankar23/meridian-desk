import os
import time
import boto3
from botocore.config import Config
from botocore.exceptions import (
    ClientError,
    ConnectTimeoutError,
    EndpointConnectionError,
    ReadTimeoutError,
)
from dotenv import load_dotenv

RETRYABLE_ERROR_CODES = {
    "ThrottlingException",
    "TooManyRequestsException",
    "ServiceUnavailableException",
    "ModelTimeoutException",
    "InternalServerException",
}


def ask_once(question: str, model_id: str = None, temperature: float = None) -> dict:
    # 1. Setup & Client Initialization
    load_dotenv()
    region = os.getenv("AWS_DEFAULT_REGION", "us-east-1")
    resolved_model_id = model_id or os.getenv("DESK_MODEL", "global.anthropic.claude-sonnet-5-5")
    client = boto3.client("bedrock-runtime", region_name=region, config=Config(retries={"total_max_attempts": 1}))

    # Build converse parameters
    inference_config = {"maxTokens": 1024}
    if temperature is not None:
        inference_config["temperature"] = temperature

    system_prompt = [
        {
            "text": (
                "You are Desk, the customer operations assistant for Meridian Supply Co., "
                "a B2B distributor of industrial supplies. Answer clearly and concisely."
            )
        }
    ]
    messages = [{"role": "user", "content": [{"text": question}]}]

    # 2. The 3-Attempt Retry Loop with Exponential Backoff
    start = time.perf_counter()
    response = None

    for attempt in range(3):
        try:
            response = client.converse(
                modelId=resolved_model_id,
                system=system_prompt,
                messages=messages,
                inferenceConfig=inference_config,
            )
            break
        except (EndpointConnectionError, ConnectTimeoutError, ReadTimeoutError) as e:
            if attempt < 2:
                time.sleep(2**attempt)
                continue
            raise RuntimeError(
                f"Bedrock connection failed after 3 attempts: {e}"
            ) from e
        except ClientError as e:
            error_code = e.response.get("Error", {}).get("Code", "")
            if error_code in RETRYABLE_ERROR_CODES and attempt < 2:
                time.sleep(2**attempt)
                continue
            raise RuntimeError(
                f"Bedrock API error ({error_code}) after {attempt + 1} attempt(s): {e}"
            ) from e

    # 3. Extract Response, Tokens, Latency & Cost
    latency = time.perf_counter() - start
    content_blocks = response["output"]["message"]["content"]
    answer = "".join(block.get("text", "") for block in content_blocks)

    usage = response["usage"]
    input_tokens = usage["inputTokens"]
    output_tokens = usage["outputTokens"]

    cost = (input_tokens * 2.00 / 1_000_000) + (output_tokens * 10.00 / 1_000_000)

    return {
        "answer": answer,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "latency": latency,
        "cost": cost,
    }
