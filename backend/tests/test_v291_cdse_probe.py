from uuid import UUID

import httpx
import pytest

from scripts.v291_cdse_probe import probe_range


@pytest.mark.parametrize('status,verified', [(206, True), (200, False)])
def test_range_probe_reports_only_http_evidence_and_never_reads_archive(status, verified):
    class UnreadableBody(httpx.SyncByteStream):
        def __iter__(self):
            raise AssertionError('探测不得读取 ZIP 正文')

    def handle(request):
        assert request.headers['Range'] == 'bytes=0-0'
        return httpx.Response(status, headers={'Content-Range': 'bytes 0-0/5000', 'ETag': '"version"'},
                              stream=UnreadableBody())

    observation = probe_range(str(UUID(int=17)), 'test-only', transport=httpx.MockTransport(handle))
    assert observation['bytes_0_0_confirmed'] is verified
    assert observation['strong_etag_present'] is True
    assert 'version' not in str(observation)
