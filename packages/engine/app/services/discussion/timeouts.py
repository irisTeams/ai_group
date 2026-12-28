"""Wall-clock bounds complement provider socket timeouts; no automatic retries."""
MODEL_CALL_TIMEOUT = 300
MODEL_IDLE_TIMEOUT = 90
READING_TIMEOUT = 90


def call_timeout(phase):
    return {'search_plan': 45, 'session_title': 30, 'memory_extract': 90,
            'file_reading': READING_TIMEOUT}.get(phase, MODEL_CALL_TIMEOUT)
