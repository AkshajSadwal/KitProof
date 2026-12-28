ROLE_ACTIONS = {
    "optimization": {"accept_optimize", "catalog", "basket"},
    "packing": {"accept_pack", "slip"},
}


def discover(profiles, config, requester):
    requester_owner = config["agents"][requester]["owner"]
    eligible = {role: [] for role in ROLE_ACTIONS}
    reasons = []
    for role, needed in ROLE_ACTIONS.items():
        for profile in profiles:
            agent = config["agents"].get(profile["id"], {})
            if profile["id"] == requester or agent.get("owner") == requester_owner:
                reason = "Requester or same owner."
            elif role not in agent.get("skills", []):
                reason = f"Missing {role} capability."
            elif not needed <= set(agent.get("permissions", [])):
                reason = f"Missing required {role} permissions."
            else:
                reason = "Eligible."
                eligible[role].append(profile)
            reasons.append({"agent": profile["id"], "role": role, "score": profile["score"],
                            "reason": reason})
    pairs = []
    for optimizer in eligible["optimization"]:
        for packer in eligible["packing"]:
            if optimizer["owner"] != packer["owner"] and optimizer["id"] != packer["id"]:
                pairs.append((optimizer, packer))
            else:
                reasons.append({"agent": f'{optimizer["id"]}/{packer["id"]}', "role": "pair",
                                "score": None, "reason": "Partners must have distinct owners."})
    pairs.sort(key=lambda pair: (-pair[0]["score"], -pair[1]["score"],
                                 pair[0]["id"], pair[1]["id"]))
    ranked = [{"optimizer": first["id"], "packer": second["id"]} for first, second in pairs]
    return (ranked[0] if ranked else None), {"candidates": reasons, "ranking": ranked}
