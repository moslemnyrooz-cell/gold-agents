from .ict_liquidity import ICTLiquidity

# سجل الاستراتيجيات: أضف استراتيجيتك الجديدة هنا ثم فعّلها في config.yaml
REGISTRY = {
    ICTLiquidity.key: ICTLiquidity,
}


def load_strategies(cfg: dict):
    out = []
    for item in cfg.get("strategies", [{"key": "ict_liquidity"}]):
        cls = REGISTRY[item["key"]]
        out.append(cls(item.get("params")))
    return out
