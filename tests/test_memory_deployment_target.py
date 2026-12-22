"""本机和生产各自校验固定的记忆库，不能以待校验的配置覆盖目标。"""
from dataclasses import replace
import os
from pathlib import Path
import subprocess
import sys

import pytest


LOCAL = "test_memory_long_collection"
PRODUCTION = "new_lxm_memory_long_collection"


@pytest.mark.parametrize("environment,allowed,other", [
    ("local-docker:lxmfor", LOCAL, PRODUCTION),
    ("production", PRODUCTION, LOCAL),
    ("local-docker:other", PRODUCTION, LOCAL),
])
def test_startup_pins_provider_and_vector_client_to_same_target(environment, allowed, other):
    # 两个模块均在导入时绑定目标。为每种启动环境使用新进程，避免污染其他用例。
    subprocess.run(
        [sys.executable, "-B", "-m", "tests.test_memory_deployment_target", allowed, other],
        cwd=Path(__file__).resolve().parents[1],
        env=dict(os.environ, MEMORY_RUNTIME_ENVIRONMENT_ID=environment, DASHVECTOR_COLLECTION_NAME=other),
        check=True,
    )


def check_target(allowed, other):
    from backend.services.memory_effective_config import EffectiveConfigError, provider_from_record
    from backend.utils.memory_vector_client import MemoryVectorClient

    record = dict(source="never_published", version=0, revision=0)
    config = dict(endpoint="https://cluster.example.test", api_key="fixture", collection_name=allowed)
    provider = provider_from_record("dashvector", record, {"dashvector": config})
    MemoryVectorClient(provider)
    for name in (other, "arbitrary"):
        with pytest.raises(EffectiveConfigError, match="target_mismatch"):
            provider_from_record("dashvector", record, {"dashvector": dict(config, collection_name=name)})
        with pytest.raises(ValueError, match="target_profile_invalid"):
            MemoryVectorClient(replace(provider, collection_name=name))


if __name__ == "__main__":
    check_target(*sys.argv[1:])
