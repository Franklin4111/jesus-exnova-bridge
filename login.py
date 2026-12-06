
from exnovaapi.http.resource import Resource


class Login(Resource):
    """Autenticación HTTP de Exnova."""

    url = ""

    def _post(self, data=None, headers=None):
        return self.api.send_http_request_v2(
            method="POST",
            url="https://auth.trade.exnova.com/api/v2/login",
            data=data,
            headers=headers
        )

    def __call__(self, username, password):
        data = {
            "identifier": username,
            "password": password
        }

        return self._post(data=data)
