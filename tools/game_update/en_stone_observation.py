"""Bounded candidate observation of the previously verified Wang S3 registry.

Plain location/origin/trigger fields only. No actions, protected values, or
assertions of visibility or lifetime. The exact EN field offsets are pinned
in the existing build profile; generic container layout remains a candidate.
"""
import struct

from tools.game_update.en_observation_profile import OFFSET, PROFILE


class StoneReadError(ValueError):
    pass


def check(ok, reason):
    if not ok:
        raise StoneReadError(reason)


def collect(io, controller, static, guards, expected, clock, *,
            reader_session_id, battle_id, stage_requests):
    o = PROFILE["stone_candidate_fields"]
    roots = dict(zip(guards, expected))
    names = {}

    def remember(addr, size):
        check(type(addr) is int and addr > 0 and 0 < size <= 192,
              "stone_invalid_request")
        req = (addr, size)
        if req not in roots:
            roots[req] = io.read(addr, size)
        return roots[req]

    def ptr(addr):
        return struct.unpack("<Q", remember(addr, 8))[0]

    def identity(addr, name=None, namespaces=None):
        check(addr != 0, "stone_null_object")
        klass = ptr(addr)
        if klass not in names:
            names[klass] = io.class_identity(klass)
        found = names[klass]
        check(name is None or found[0] == name, "stone_class_mismatch")
        check(namespaces is None or found[1] in namespaces, "stone_namespace_mismatch")
        return found

    def array(addr, name, namespaces, limit):
        identity(addr, name, namespaces)
        n = struct.unpack("<Q", remember(addr + o["array_length"], 8))[0]
        check(n <= limit, "stone_array_limit")
        return n

    def pointers(addr, count):
        values = []
        for i in range(0, count, 24):
            size = min(24, count-i)
            values.extend(struct.unpack("<" + "Q"*size,
                remember(addr + o["array_items"] + i*8, size*8)))
        check(len(set(v for v in values if v)) == sum(bool(v) for v in values),
              "stone_duplicate_member")
        return values

    def dictionary(addr, limit):
        identity(addr, "Dictionary`2", ("System.Collections.Generic",))
        entries, count, free_list, free_count, version = struct.unpack(
            "<Qiiii", remember(addr + o["dictionary_entries"], 24))
        capacity = array(entries, "Entry[]", ("", "System.Collections.Generic"), 4096)
        check(0 <= free_count <= count <= min(capacity, limit),
              "stone_dictionary_size")
        check(-1 <= free_list < max(1, count), "stone_free_list_invalid")
        active = []
        for i in range(0, count, 8):
            n = min(8, count-i)
            raw = remember(entries + o["array_items"] + i*24, n*24)
            for j in range(n):
                h, nxt, key, value = struct.unpack_from("<iiQQ", raw, j*24)
                if h < 0:
                    continue
                check(-1 <= nxt < count and value != 0, "stone_dictionary_entry_invalid")
                active.append((key, value))
        check(len(active) == count-free_count and len({k for k, _ in active}) == len(active)
              and len({v for _, v in active}) == len(active),
              "stone_dictionary_membership")
        return active

    def string(addr):
        identity(addr, "String", ("System",))
        n = struct.unpack("<i", remember(addr + OFFSET["string_length"], 4))[0]
        check(0 < n <= 96, "stone_string_length")
        return remember(addr + OFFSET["string_data"], n*2).decode("utf-16-le")

    map_addr = ptr(controller + o["controller_map"])
    identity(map_addr, "Map", ("Torappu.Battle",))
    tiles = ptr(map_addr + o["map_tiles"])
    identity(tiles, "Tiles2D")
    tile_array, cols, rows = struct.unpack("<Qii", remember(tiles + o["tiles_header"], 16))
    check(1 <= rows <= 128 and 1 <= cols <= 128 and rows*cols <= 512,
          "stone_map_dimensions")
    check(identity(tile_array)[0].endswith("[]"), "stone_map_array_class")
    check(struct.unpack("<Q", remember(tile_array + o["array_length"], 8))[0]
          == rows*cols, "stone_map_array_size")

    env = ptr(controller + o["controller_environment"])
    identity(env, "GlobalEnvSystemController", ("Torappu.Battle",))
    registry = dictionary(ptr(env + o["environment_registry"]), 128)
    matches = [v for k, v in registry if string(k) == "env_043_stone_trigger"]
    check(len(matches) == 1, "stone_environment_unavailable")
    system = matches[0]
    identity(system, "GlobalEnvSystem", ("Torappu.Battle",))
    check(string(ptr(system + o["environment_id"])) == "env_043_stone_trigger",
          "stone_environment_id_mismatch")
    managers = ptr(system + o["environment_managers"])
    count = array(managers, "EnvManager[]", ("", "Torappu.Battle"), 32)
    matching = [v for v in pointers(managers, count) if v and
                identity(v) == ("WangStoneTriggerManager", "Torappu.Battle")]
    check(len(matching) == 1, "stone_manager_unavailable")
    maps = ptr(matching[0] + o["manager_maps"])
    identity(maps, "List`1", ("System.Collections.Generic",))
    backing, count, version = struct.unpack("<Qii", remember(maps + o["list_items"], 16))
    cap = array(backing, "StoneTriggerMap[]", ("", "Torappu.Battle"), 16)
    check(count == 3 and cap >= count, "stone_map_list_size")
    by_type = {}
    for value in pointers(backing, count):
        identity(value, "StoneTriggerMap", ("", "Torappu.Battle"))
        kind = struct.unpack("<i", remember(value + o["map_stone_type"], 4))[0]
        check(kind in (0, 1, 2) and kind not in by_type, "stone_map_type")
        by_type[kind] = value

    # Only the S3 registry was independently verified in P6-I4.
    records = []
    for key, value in dictionary(ptr(by_type[2] + o["map_dictionary"]), rows*cols):
        identity(value, "StoneInfo", ("", "Torappu.Battle"))
        triggered, row, col, is_token = struct.unpack(
            "<B3xiiB", remember(value + o["info_triggered"], 13))
        kr, kc = struct.unpack("<ii", struct.pack("<Q", key))
        check((row, col) == (kr, kc) and 0 <= row < rows and 0 <= col < cols,
              "stone_key_position_mismatch")
        check(triggered in (0, 1) and is_token in (0, 1), "stone_flag_invalid")
        records.append({"tile": {"row": row, "col": col},
                        "origin": "manual" if is_token else "generated",
                        "triggered": bool(triggered)})

    # Revalidate all discovered fields and stage frame within one bounded read.
    frame_req = (static + OFFSET["clock_frame"], 4)
    request = [frame_req] + list(roots) + list(stage_requests) + [frame_req]
    check(len(request) <= getattr(io, "max_batch", 64), "stone_confirmation_budget")
    sampled = clock()
    result = io.read_many(request)
    validated = clock()
    check(len(result) == len(request) and result[0] == result[-1],
          "stone_frame_changed")
    n = len(roots)
    check(result[1:n+1] == list(roots.values()), "stone_binding_changed")
    confirmation = result[n+1:-1]
    check(len(confirmation) == len(stage_requests) and confirmation
          and confirmation[0] == confirmation[-1] == result[0],
          "stone_stage_alignment")
    frame = struct.unpack("<I", result[0])[0]
    return {"status": "candidate_observed", "scope": "stone_position_records",
            "reader_session_id": reader_session_id, "battle_id": battle_id,
            "frame": frame, "sampled_ms": sampled, "validated_ms": validated,
            "dimensions": {"rows": rows, "cols": cols,
                           "coordinates": "bottom-left-row-col"},
            "coverage": "partial_registry", "records": records,
            "_stage_confirmation": confirmation}
