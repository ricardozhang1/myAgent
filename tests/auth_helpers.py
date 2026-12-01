"""旧功能回归使用的显式身份；认证本身由独立双用户用例覆盖。"""

from uuid import UUID

from app.routers.authentication import authenticated_caller

TEST_OWNER = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")


def authorize_test_app(app):
    app.dependency_overrides[authenticated_caller] = lambda: TEST_OWNER
