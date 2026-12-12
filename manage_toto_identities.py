#!/usr/bin/env python3
"""Explicit administrative identity CRUD, never invoked by model text."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / 'dashboard'))
from identity_memory import IdentityMemory


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--store', required=True, help='Explicit identity JSON path')
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('list')
    add = sub.add_parser('add')
    add.add_argument('--name', required=True)
    add.add_argument('--kind', choices=IdentityMemory.KINDS, required=True)
    add.add_argument('--role', choices=IdentityMemory.ROLES, required=True)
    add.add_argument('--description', default='')
    add.add_argument('--approval', choices=['owner_explicit', 'person_explicit'], required=True)
    add.add_argument('--revision', type=int, required=True)
    edit = sub.add_parser('edit')
    edit.add_argument('--id', required=True)
    edit.add_argument('--name', required=True)
    edit.add_argument('--description', default='')
    edit.add_argument('--revision', type=int, required=True)
    forget = sub.add_parser('forget')
    forget.add_argument('--id', required=True)
    forget.add_argument('--revision', type=int, required=True)
    args = parser.parse_args()
    memory = IdentityMemory(args.store)
    if args.command == 'list':
        result = memory.snapshot()
    elif args.command == 'add':
        result = memory.enroll(name=args.name, kind=args.kind, role=args.role,
            description=args.description, approval=args.approval, revision=args.revision)
    elif args.command == 'edit':
        result = memory.edit(args.id, name=args.name, description=args.description, revision=args.revision)
    else:
        result = memory.forget(args.id, revision=args.revision)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
