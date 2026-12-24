# 由 devflow 生成。
import pytest

from toolkit.python_api_test_generator.runtime import assert_case, case_data, request


@pytest.mark.case_id('LISTTASKS_GET_TASKS_TASK_LIST_PAGE')
@pytest.mark.design_rule('TASK_LIST_PAGE')
def test_list_tasks成功_设计规则_task_list_page():
    inputs = case_data()
    args = inputs["business"]
    response = request(
        'task_service', 'GET', '/tasks',
        params=args['params'],
        headers=args['headers'],
    )
    assert_case(response, [
        {'status': 200},
        {'path': '$.page', 'equals': 1},
        {'path': '$.code', 'equals': 0},
    ])
