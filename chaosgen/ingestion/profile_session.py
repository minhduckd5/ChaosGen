"""HTTP session for the run's own Prometheus when it needs a login, a CA or a certificate name (school observers).

The verdict engine queries Prometheus with a ``requests.Session``. For a profile behind an authenticated https
gateway on a loopback tunnel, this session carries the profile's CA, checks the certificate against the observer's
own name and sends the saved login, all only to that one origin: no other URL ever receives the password.
A profile without these settings gets no session, so its runs behave exactly as before.
"""

from __future__ import annotations

from typing import Any, Callable, Optional

import requests
from requests.adapters import HTTPAdapter


class _OriginAdapter(HTTPAdapter):
    """Mounted for one origin: its CA, certificate name and Authorization header."""

    def __init__(self, *, ca_file: Optional[str], server_name: Optional[str], authorization: Optional[str]):
        self._ca_file, self._server_name, self._authorization = ca_file, server_name, authorization
        super().__init__(max_retries=0)

    def init_poolmanager(self, connections, maxsize, block=False, **pool_kwargs):
        if self._server_name:
            pool_kwargs["server_hostname"] = self._server_name
            pool_kwargs["assert_hostname"] = self._server_name
        super().init_poolmanager(connections, maxsize, block, **pool_kwargs)

    def send(self, request, **kwargs):
        kwargs["verify"] = self._ca_file or True
        if self._authorization:
            request.headers["Authorization"] = self._authorization
        return super().send(request, **kwargs)


def execution_prometheus(settings: Any, password_for: Optional[Callable[[str], Optional[str]]] = None
                         ) -> tuple[Optional[str], Optional[requests.Session]]:
    """(Prometheus URL, session or None) of the profile the run executes on.

    Raises ValueError when the profile asks for a login that is not saved: the run must not start blind.
    """
    import base64

    from chaosgen.config.telemetry_endpoints import execution_profile, resolve_prometheus_url
    from chaosgen.ingestion.system_profiles import Source

    url = resolve_prometheus_url(settings)
    profile = execution_profile(settings)
    if profile is None or (getattr(profile, "prometheus_url", None) or "").strip().rstrip("/") != url:
        return url, None
    username = (getattr(profile, "prometheus_username", None) or "").strip()
    ca_file = (getattr(profile, "prometheus_ca_file", None) or "").strip() or None
    server_name = (getattr(profile, "prometheus_tls_server_name", None) or "").strip() or None
    if not (username or ca_file or server_name):
        return url, None
    source = Source(origin=url, auth="basic" if username else "none", username=username or None,
                    ca_file=ca_file, tls_server_name=server_name)
    authorization = None
    if username:
        if password_for is None:
            from chaosgen.config.secrets import read_profile_password as password_for
        password = password_for(profile.profile_id)
        if not password:
            raise ValueError("No Prometheus password saved for the run's profile (Settings > Connect)")
        authorization = "Basic " + base64.b64encode(f"{username}:{password}".encode()).decode()
    session = requests.Session()
    session.trust_env = False  # never through a system proxy: the origin is a local tunnel
    session.mount(source.origin + "/", _OriginAdapter(ca_file=source.ca_file, server_name=source.tls_server_name,
                                                      authorization=authorization))
    return source.origin, session
