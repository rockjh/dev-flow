# 由 devflow 生成。
import pytest

from toolkit.python_api_test_generator.runtime import assert_case, case_data, request


@pytest.mark.case_id('LISTTASKS_GET_TASKS_INVALID_STATUS')
def test_list_tasks失败_参数_status_使用非法枚举值():
    inputs = case_data()
    args = inputs["business"]
    response = request(
        'task_service', 'GET', '/tasks',
        headers=args['headers'],
        params=args['params'],
    )
    assert_case(response, [
        {'status': 400},
        {'path': '$.code', 'equals': 'INVALID_REQUEST'},
        {'path': '$.message', 'equals': 'invalid query'},
    ])
