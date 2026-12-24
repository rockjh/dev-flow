# 由 devflow 生成。
import pytest

from toolkit.python_api_test_generator.runtime import assert_case, case_data, request


@pytest.mark.case_id('GETTASK_GET_TASKS_TASKID_INVALID_FORMAT_TASKID')
def test_get_a_task失败_参数_taskid_格式非法():
    inputs = case_data()
    args = inputs["business"]
    response = request(
        'task_service', 'GET', '/tasks/__INVALID_FORMAT__',
        headers=args['headers'],
    )
    assert_case(response, [
        {'status': 400},
        {'path': '$.code', 'equals': 'INVALID_REQUEST'},
        {'path': '$.message', 'equals': 'invalid task id'},
    ])
