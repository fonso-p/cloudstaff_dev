"""HubSpot SQL Server mirror -> local Parquet (raw layer) + DuckDB views.

Credentials: HUBSPOT_SERVER / HUBSPOT_DATABASE / HUBSPOT_USERNAME / HUBSPOT_PASSWORD (env or repo .env).
Output: paths.LOCAL / "hubspot_db" (outside git and OneDrive; holds client email text).
"""
