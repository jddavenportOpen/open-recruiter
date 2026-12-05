"""The direct-API, provider-neutral form-fill agent (PRD 6, lane A). No `claude -p`, no subscription
login anywhere in this package -- every call in here is metered by its provider and billed in dollars,
which is the only shape of call req 7 ("zero calls on any subscription login") allows into a product a
stranger pays for.
"""
