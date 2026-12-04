"""The tools the model may ask for, each declared once (`tool.Tool`) in the module of
its domain, and the registry that holds them all (`registry`).

This file imports nothing: `assistant.agent.security` imports `tools.tool`, and the
mail and web tools import `security`, which only holds while importing one module of
this package does not import the others. Import the module you need.
"""
