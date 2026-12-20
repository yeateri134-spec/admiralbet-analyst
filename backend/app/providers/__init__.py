"""External data providers (beyond the bookmaker offer itself).

Every provider declares what has been verified about it and how. Every external call goes through
base.get_json: it counts against the run's call budget, has a timeout, never logs credentials and
writes a provider_health record. Every fact kept is stored with provenance (provenance.record).
"""
