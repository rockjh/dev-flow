# 由 devflow 生成。
import pytest

from toolkit.python_api_test_generator.runtime import assert_case, case_data, request


@pytest.mark.case_id('LISTTASKS_GET_TASKS_BOUNDARY_PAGESIZE')
def test_list_tasks_分页参数_pagesize_取边界值_0():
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
