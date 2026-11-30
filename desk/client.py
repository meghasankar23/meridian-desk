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

SYSTEM_PROMPT = [
    {
        "text": (
            "You are Desk, the customer operations assistant for Meridian Supply Co., "
            "a B2B distributor of industrial supplies. Maintain a professional, helpful, and concise tone. "
            "Only state facts you know from the conversation; if you do not know an answer or lack company data, "
            "explicitly say so rather than guessing."
        )
    }
]


def _get_client_and_model(model_id: str | None = None):
    load_dotenv()
    region = os.getenv("AWS_DEFAULT_REGION", "us-east-1")
    resolved_model_id = model_id or os.getenv("DESK_MODEL", "global.anthropic.claude-sonnet-5-5")
    client = boto3.client(
        "bedrock-runtime",
        region_name=region,
        config=Config(retries={"total_max_attempts": 1}),
    )
    return client, resolved_model_id


def ask_once(question: str, model_id: str | None = None, temperature: float | None = None) -> dict:
    client, resolved_model_id = _get_client_and_model(model_id)

    inference_config = {"maxTokens": 2048}
    if temperature is not None:
        inference_config["temperature"] = temperature

    messages = [{"role": "user", "content": [{"text": question}]}]
    start = time.perf_counter()
    response = None

    for attempt in range(3):
        try:
            response = client.converse(
                modelId=resolved_model_id,
                system=SYSTEM_PROMPT,
                messages=messages,
                inferenceConfig=inference_config,
            )
            break
        except (EndpointConnectionError, ConnectTimeoutError, ReadTimeoutError) as e:
            if attempt < 2:
                time.sleep(2**attempt)
                continue
            raise RuntimeError(f"Bedrock connection failed after 3 attempts: {e}") from e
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


def stream_chat(messages: list[dict], model_id: str | None = None) -> dict:
    client, resolved_model_id = _get_client_and_model(model_id)
    inference_config = {"maxTokens": 2048}

    start = time.perf_counter()
    response = None

    for attempt in range(3):
        try:
            response = client.converse_stream(
                modelId=resolved_model_id,
                system=SYSTEM_PROMPT,
                messages=messages,
                inferenceConfig=inference_config,
            )
            break
        except (EndpointConnectionError, ConnectTimeoutError, ReadTimeoutError) as e:
            if attempt < 2:
                time.sleep(2**attempt)
                continue
            raise RuntimeError(f"Bedrock connection failed after 3 attempts: {e}") from e
        except ClientError as e:
            error_code = e.response.get("Error", {}).get("Code", "")
            if error_code in RETRYABLE_ERROR_CODES and attempt < 2:
                time.sleep(2**attempt)
                continue
            raise RuntimeError(
                f"Bedrock API error ({error_code}) after {attempt + 1} attempt(s): {e}"
            ) from e

    chunks = []
    input_tokens = 0
    output_tokens = 0

    for event in response["stream"]:
        if "contentBlockDelta" in event:
            delta = event["contentBlockDelta"]["delta"]
            if "text" in delta:
                text = delta["text"]
                print(text, end="", flush=True)
                chunks.append(text)
        elif "metadata" in event:
            usage = event["metadata"].get("usage", {})
            input_tokens = usage.get("inputTokens", 0)
            output_tokens = usage.get("outputTokens", 0)

    print()  # Final newline after streaming finishes
    latency = time.perf_counter() - start
    cost = (input_tokens * 2.00 / 1_000_000) + (output_tokens * 10.00 / 1_000_000)

    return {
        "answer": "".join(chunks),
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "latency": latency,
        "cost": cost,
    }