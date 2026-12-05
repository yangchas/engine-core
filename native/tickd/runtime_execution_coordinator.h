#pragma once

#include "redis_command_executor.h"
#include "runtime_pipeline.h"
#include "tdengine_command_executor.h"

namespace tickd {

struct RuntimeExecutionResult {
    bool ok = true;
    bool redis_executed = false;
    bool tdengine_executed = false;
    int redis_committed_quotes = 0;
    RedisExecutionResult redis;
    TDengineExecutionResult tdengine;
};

struct RuntimePreflightResult {
    bool ok = true;
    bool redis_checked = false;
    bool tdengine_checked = false;
    RedisExecutionResult redis;
    TDengineExecutionResult tdengine;
    std::string error;
};

class RuntimeExecutionCoordinator {
public:
    RuntimeExecutionCoordinator(IRedisCommandExecutor& redis_executor, ITDengineCommandExecutor& tdengine_executor);

    RuntimePreflightResult preflight(bool check_redis, bool check_tdengine);
    RuntimeExecutionResult execute_and_commit(RuntimePipeline& pipeline, const RuntimePipelineResult& batch_result);
    RuntimeExecutionResult execute_clock_and_commit(RuntimePipeline& pipeline, const RuntimePipelineResult& clock_result);
    RuntimePreflightResult recheck_after_reset(bool check_redis, bool check_tdengine);
    void reset_all_connections();

private:
    RuntimeExecutionResult execute_ordered(RuntimePipeline& pipeline, const RuntimePipelineResult& result, bool redis_first);
    IRedisCommandExecutor& redis_executor_;
    ITDengineCommandExecutor& tdengine_executor_;
};

}  // namespace tickd
