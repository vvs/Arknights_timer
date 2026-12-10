"""Experimental UnitManager membership and plain entity IDs.

Only named version-pinned fields; no protected counters or game actions.
Membership refers to the game's collection, not necessarily visible/alive units.
"""
import re
import struct
from tools.game_update.en_observation_profile import OFFSET, PROFILE


class UnitReadError(ValueError):
    pass


def check(ok, reason):
    if not ok:
        raise UnitReadError(reason)


def unpack_q(raw):
    return struct.unpack("<Q", raw)[0]


def unpack_i(raw):
    return struct.unpack("<i", raw)[0]


def batches(io, requests):
    return [v for i in range(0, len(requests), 64)
            for v in io.read_many(requests[i:i+64])]


def collect(io, controller, slot, static, core_guard_requests, core_guard_values, clock):
    # Candidate fields are deliberately isolated from previously validated core.
    o = {k: v["offset"] for k, v in PROFILE["unit_candidate_fields"].items()}
    started = clock()
    roots = list(core_guard_requests)
    expected = list(core_guard_values)
    def remember(addr, size, raw=None):
        value = io.read(addr, size) if raw is None else raw
        roots.append((addr, size))
        expected.append(value)
        return value
    def ptr(addr):
        return unpack_q(remember(addr,8))
    class_names = {}
    def class_identity(k):
        if k not in class_names:
            class_names[k] = io.class_identity(k)
        return class_names[k]

    def identity(addr, expected_class=None):
        k = ptr(addr)
        name = class_identity(k)
        if expected_class is not None:
            check(name == expected_class, "unit_class_mismatch")
        return name

    manager = ptr(controller+o["controller_unit_manager"])
    identity(manager,("UnitManager","Torappu.Battle"))
    domains = {}
    seen = set()
    for kind, field, class_name in (("allies","manager_characters","Character"),
                                    ("enemies","manager_enemies","Enemy")):
        container = ptr(manager+o[field])
        identity(container,("UnorderedArray`1","Torappu"))
        array = ptr(container+o["unordered_items"])
        count = unpack_i(remember(container+o["unordered_count"],4))
        check(0 <= count <= 96, "unit_count_out_of_range")
        if array:
            array_class = identity(array)
            check(array_class[0].endswith("[]"),"unit_array_type_mismatch")
            capacity = unpack_q(remember(array+o["array_length"],8))
            check(count <= capacity <= 16384,"unit_array_capacity_invalid")
        else:
            check(count == 0,"unit_array_missing")
        members = []
        for i in range(0,count,24):
            size = min(24,count-i)*8
            raw = remember(array+o["array_items"]+i*8,size)
            members += struct.unpack("<"+"Q"*(size//8),raw)
        check(all(members) and len(set(members)) == len(members)
              and not seen.intersection(members),"unit_membership_invalid")
        seen.update(members)
        entities = []
        partial = False
        for i, member in enumerate(members):
            klass = ptr(member)
            name, namespace = class_identity(klass)
            item = {"sample_member_index":i,"class_name":name}
            accepted = (name,namespace) == (class_name,"Torappu.Battle")
            if kind == "allies" and (name,namespace) == ("Token","Torappu.Battle"):
                # Only use the inherited field if the verified parent chain
                # reaches Character or Entity, not merely from the class name.
                ancestor = klass
                visited = {ancestor}
                for _ in range(8):
                    ancestor = ptr(ancestor+OFFSET["class_parent"])
                    if not ancestor or ancestor in visited:
                        break
                    visited.add(ancestor)
                    if class_identity(ancestor) in (("Character","Torappu.Battle"),
                                                    ("Entity","Torappu.Battle")):
                        accepted = True
                        break
            if accepted:
                string = ptr(member+o["entity_id"])
                if string:
                    identity(string,("String","System"))
                    length = unpack_i(remember(string+OFFSET["string_length"],4))
                    if 0 < length <= 96:
                        raw = remember(string+OFFSET["string_data"],length*2)
                        text = raw.decode("utf-16-le")
                        if re.fullmatch(r"[A-Za-z0-9_#.-]+",text):
                            item["type_id"] = text
            if "type_id" not in item:
                partial = True
            entities.append(item)
        domains[kind] = {"membership":"complete","identity_coverage":"partial" if partial else "complete",
                         "count":count,"entities":entities}

    # Re-read all roots/headers, member pointers, class pointers and IDs.
    # Require the final confirmation pass to fit inside one logical frame.
    f = (static+OFFSET["clock_frame"],4)
    start_frame = io.read(*f)
    actual = batches(io, roots)
    end_frame = io.read(*f)
    check(start_frame == end_frame,"unit_frame_changed")
    check(actual == expected,"unit_binding_changed")
    ended = clock()
    check(0 <= ended-started <= 200,"unit_observation_expired")
    return {"status":"candidate_observed","scope":"unit_manager_membership",
            "identity_scope":"sample_only","frame":struct.unpack("<I",end_frame)[0],
            "sampled_ms":started,"validated_ms":ended,"collections":domains}
