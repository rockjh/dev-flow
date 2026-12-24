# 由 devflow 生成。
import pytest

from toolkit.python_api_test_generator.runtime import assert_case, case_data, request


@pytest.mark.case_id('GETTASK_GET_TASKS_TASKID_MISSING_X_TENANT_ID')
def test_get_a_task失败_缺少必填_header_x_tenant_id():
    inputs = case_data()
    args = inputs["business"]
    response = request(
        'task_service', 'GET', '/tasks/00000000-0000-4000-8000-000000000001',
        omit_headers=args['omit_headers'],
    )
    assert_case(response, [
        {'status': 400},
        {'path': '$.code', 'equals': 'INVALID_REQUEST'},
        {'path': '$.message', 'equals': 'invalid task id'},
    ])
