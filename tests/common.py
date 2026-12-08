from sdqm.risk.sizing import CostModel, Quote, SymbolSpec

# Gold spec used by the tests (tick size 0.001, 100 oz contract). Real values are read from MT5 in a later milestone.
GOLD = SymbolSpec(tick_size=0.001, tick_value_profit=0.1, tick_value_loss=0.1, contract_size=100,
                  volume_min=0.01, volume_max=200, volume_step=0.01, digits=3, point=0.001, stops_level_points=50)
QUOTE = Quote(bid=4000.000, ask=4000.200)
COSTS = CostModel(slippage=0.05, commission_per_lot=0.0)
