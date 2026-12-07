"""Ordering under uncertainty: a cost model, a simulator driven by real demand and real delivery-time spread, and ordering policies to compare.

Why this exists: the original planner (`copilot.planning`) asks "what do I need and when, so every order is on time?" and ignores what
stock costs, how much money it ties up, and that delivery times vary. This package asks the question a buyer actually has: how much to
order, and when, to make total cost lowest while keeping customers served?
"""
