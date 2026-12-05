"""A conservative projection of application receipts, without wire-byte estimates."""


def byte_observation(receipt, *, interval=None):
    return {
        'range_requested_bytes': 0 if interval is None else interval[1] - interval[0] + 1,
        'response_body_budget': receipt.requested_body,
        'response_body_bytes_consumed': receipt.received_body,
        'response_body_bytes_accepted': receipt.accepted_body,
        'response_body_bytes_overdelivered': receipt.rejected_chunk,
        'body_reads': receipt.body_reads,
        'tls_pending_at_headers': receipt.tls_pending_at_headers,
        'tls_pending_at_end': receipt.tls_pending_at_end,
        'response_header_bytes': None,
        'tls_record_bytes': None,
        'socket_received_bytes': None,
        'wire_bytes': None,
    }
