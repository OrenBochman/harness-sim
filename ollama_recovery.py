"""Bounded recovery for a local Ollama service. No shell or interactive escalation."""
import subprocess
from time import sleep
from urllib.error import HTTPError


def retryable(exc):
    return not isinstance(exc,HTTPError) or exc.code in (408,429) or 500<=exc.code<600


def recover(report):
    for prefix in (['systemctl','--user'], ['systemctl']):
        try:
            attempt = subprocess.run([*prefix,'--no-ask-password','restart','ollama.service'],
                                     timeout=60,capture_output=True)
            if attempt.returncode == 0:
                report('Restarted local Ollama service')
                sleep(3)
                return True
        except (OSError,subprocess.TimeoutExpired):
            continue
    report('Service restart unavailable · check systemctl permissions for ollama.service')
    return False
