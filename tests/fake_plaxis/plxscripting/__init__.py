"""A small stand-in for PLAXIS's plxscripting package, for tests without PLAXIS.

Ports: 10000 answers as PLAXIS 2D Input, 10001 as Output; any other port is not active. The password is
"secret" unless FAKE_PLAXIS_PASSWORD says otherwise. A wrong password fails on the first model request with
the same words PLAXIS uses ("failed to decrypt the request").
"""
