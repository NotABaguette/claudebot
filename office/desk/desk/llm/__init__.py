"""L1: model client for the on-prem gateway, one-shot step runner, fake gateway.

``desk.llm.client``        GatewayClient (async), SyncGatewayClient (the ModelClient protocol), config
``desk.llm.steps``         run_step / run_step_outcome, ladders, checker family rule
``desk.llm.fake_gateway``  FakeGateway (in-process transport or local HTTP server)
"""
