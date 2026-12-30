"""Shared journal compare-and-set primitive; service policies remain separate."""


def require_single_transition(cursor):
    if cursor.rowcount != 1:
        raise RuntimeError('Operation phase conflict')
