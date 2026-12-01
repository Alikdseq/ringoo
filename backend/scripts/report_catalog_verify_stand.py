"""
Read-only отчёт по изолированному стенду: дерево, 28 mains, counts, integrity.
"""

from __future__ import annotations

import json
from collections import defaultdict, deque


def main() -> None:
    from apps.products.catalog_mains import MAIN_SECTION_SPECS
    from apps.products.category_tree import iter_descendant_ids
    from apps.products.management.commands.configure_catalog_mains import _resolve_category
    from apps.products.models import Category, Product

    cats = list(Category.objects.all().only("id", "title", "slug", "onec_code", "parent_id", "is_active"))
    by_id = {c.id: c for c in cats}
    children: dict = defaultdict(list)
    for c in cats:
        children[c.parent_id].append(c)

    def chain(cat: Category) -> list[Category]:
        out = []
        cur = cat
        seen = set()
        while cur is not None:
            if cur.id in seen:
                out.append(cur)
                break
            seen.add(cur.id)
            out.append(cur)
            cur = by_id.get(cur.parent_id) if cur.parent_id else None
        return list(reversed(out))

    def depth(cat: Category) -> int:
        return len(chain(cat))

    # integrity
    missing_parents = []
    for c in cats:
        if c.parent_id and c.parent_id not in by_id:
            missing_parents.append(str(c.id))

    cycles = []
    for c in cats:
        seen = set()
        cur = c
        while cur is not None:
            if cur.id in seen:
                cycles.append(str(c.id))
                break
            seen.add(cur.id)
            cur = by_id.get(cur.parent_id) if cur.parent_id else None

    max_depth = max((depth(c) for c in cats), default=0)
    roots = [c for c in cats if c.parent_id is None]
    with_direct = Product.objects.values("category_id").distinct().count()
    empty_leaf = []
    empty_with_kids = []
    for c in cats:
        pc = Product.objects.filter(category_id=c.id).count()
        kids = children.get(c.id, [])
        if pc == 0 and not kids:
            empty_leaf.append(c)
        if pc == 0 and kids:
            empty_with_kids.append(c)

    print("=== STATS ===")
    print(
        json.dumps(
            {
                "categories": len(cats),
                "roots": len(roots),
                "max_depth": max_depth,
                "products": Product.objects.count(),
                "categories_with_direct_products": with_direct,
                "empty_leaves": len(empty_leaf),
                "empty_with_children": len(empty_with_kids),
                "missing_parents": len(missing_parents),
                "cycles": len(cycles),
            },
            ensure_ascii=False,
            indent=2,
        )
    )

    print("\n=== ROOTS ===")
    for c in sorted(roots, key=lambda x: x.title):
        print(f"- {c.title} id={c.id} slug={c.slug} kids={len(children.get(c.id, []))}")

    print("\n=== MAIN SECTIONS RESOLVE ===")
    for spec in MAIN_SECTION_SPECS:
        if not spec.onec_title and not spec.slug and not spec.onec_code:
            print(
                f"SKIP_NO_NODE|{spec.sort}|{spec.desired_label}|{spec.note}"
            )
            continue
        cat, status = _resolve_category(spec)
        if status != "matched" or cat is None:
            print(
                f"{status.upper()}|{spec.sort}|{spec.desired_label}|title={spec.onec_title!r}|"
                f"slug={spec.slug!r}|onec={spec.onec_code!r}"
            )
            continue
        ch = chain(cat)
        desc = iter_descendant_ids(cat.id)
        direct_pc = Product.objects.filter(category_id=cat.id).count()
        sub_pc = Product.objects.filter(category_id__in=[cat.id, *desc]).count()
        kids = children.get(cat.id, [])
        print(
            "MATCHED|"
            f"sort={spec.sort}|desired={spec.desired_label}|title={cat.title}|"
            f"id={cat.id}|slug={cat.slug}|onec={cat.onec_code}|"
            f"parent_id={cat.parent_id}|parent_title={(by_id[cat.parent_id].title if cat.parent_id in by_id else None)}|"
            f"chain={' > '.join(x.title for x in ch)}|"
            f"direct_kids={len(kids)}|descendants={len(desc)}|"
            f"direct_products={direct_pc}|subtree_products={sub_pc}"
        )
        # immediate children names
        if kids:
            print(
                "  children: "
                + ", ".join(sorted(k.title for k in kids)[:30])
                + (" ..." if len(kids) > 30 else "")
            )

    # Automagnitoly dual access
    print("\n=== AVTOMAGNITOLY DUAL ===")
    auto = Category.objects.filter(title="Автомагнитолы").first()
    home = Category.objects.filter(title="6.Бытовая техника").first()
    if auto and home:
        print(
            f"auto id={auto.id} parent_id={auto.parent_id} "
            f"is_child_of_home={auto.parent_id==home.id}"
        )
        print(f"home id={home.id} chain_auto={' > '.join(x.title for x in chain(auto))}")

    # sample product bindings
    print("\n=== SAMPLE PRODUCT BINDINGS ===")
    for p in Product.objects.order_by("id")[:5]:
        print(f"{p.id} -> {p.category_id} ({p.category.title})")


if __name__ == "__main__":
    import os
    import django

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.development")
    django.setup()
    main()
