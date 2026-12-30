"""Human-only approval CLI; never expose this process or the database to an AI client."""
import argparse
import json
import sys
from mailbridge import store


def main():
    parser = argparse.ArgumentParser(description='Review and approve or reject local mail drafts')
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('list')
    sub.add_parser('batches', help='Recent mark_all_read batches (IDs usable with undo_mark_all_read)')
    show = sub.add_parser('show'); show.add_argument('draft_id')
    for command in ('approve', 'reject'):
        p = sub.add_parser(command)
        p.add_argument('draft_id')
        p.add_argument('--actor', required=True, help='Operator identity for the audit log (self-reported)')
    args = parser.parse_args()
    try:
        if args.command == 'list':
            print(json.dumps(store.list_drafts(), indent=2, ensure_ascii=True))
        elif args.command == 'batches':
            print(json.dumps(store.list_flag_batches(), indent=2, ensure_ascii=True))
        elif args.command == 'show':
            print(json.dumps(store.get_draft(args.draft_id), indent=2, ensure_ascii=True))
        else:
            draft = store.get_draft(args.draft_id)
            if draft['state'] != 'pending':
                raise ValueError('Draft is not pending')
            print(json.dumps(draft, indent=2, ensure_ascii=True))
            print('\nReview all recipients including Cc/Bcc, subject, both bodies and attachment hashes above. Operator identity is self-reported.')
            word = args.command.upper()
            if input(f'Type {word} to confirm: ').strip() != word:
                print('Cancelled; no change made.', file=sys.stderr)
                return 1
            store.decide(args.draft_id, 'approved' if args.command == 'approve' else 'rejected', args.actor, snapshot=draft['snapshot'])
            print('Decision recorded.')
        return 0
    except (ValueError, EOFError) as exc:
        print(f'Error: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
