"""Task 1: the inventory command is read-only and complete (Plan D)."""

import json

import pytest
from django.core.management import call_command

from apps.content.models import GraphEdge, GraphNode, GraphVersion


@pytest.mark.django_db
def test_inventory_contains_every_node_and_edge(tmp_path):
    version = GraphVersion.objects.create(locale='en', status='draft')
    source = GraphNode.objects.create(
        version=version,
        node_id='source',
        label='Source',
        type='concept',
        color_role='primary',
        icon_role='circle',
    )
    target = GraphNode.objects.create(
        version=version,
        node_id='target',
        label='Target',
        type='concept',
        color_role='secondary',
        icon_role='square',
    )
    GraphEdge.objects.create(
        version=version,
        source=source,
        target=target,
        relation_type='related-to',
    )

    out = tmp_path / 'inventory.json'
    call_command('atlas_graph_inventory', '--json', str(out))
    payload = json.loads(out.read_text(encoding='utf-8'))

    assert payload['versions'] == [
        {
            'versionId': version.id,
            'locale': 'en',
            'status': 'draft',
            'nodes': [
                {
                    'nodeId': 'source',
                    'type': 'concept',
                    'label': 'Source',
                    'position': {'x': None, 'y': None, 'z': None},
                    'relatedRecords': [],
                },
                {
                    'nodeId': 'target',
                    'type': 'concept',
                    'label': 'Target',
                    'position': {'x': None, 'y': None, 'z': None},
                    'relatedRecords': [],
                },
            ],
            'edges': [
                {
                    'id': 'source->target:related-to',
                    'source': 'source',
                    'target': 'target',
                    'relationType': 'related-to',
                    'directed': True,
                    'weight': 0,
                }
            ],
            'groups': [],
        }
    ]


@pytest.mark.django_db
def test_inventory_performs_no_writes(tmp_path):
    before = {
        'versions': GraphVersion.objects.count(),
        'nodes': GraphNode.objects.count(),
        'edges': GraphEdge.objects.count(),
    }
    out = tmp_path / 'inventory.json'
    call_command('atlas_graph_inventory', '--json', str(out))
    after = {
        'versions': GraphVersion.objects.count(),
        'nodes': GraphNode.objects.count(),
        'edges': GraphEdge.objects.count(),
    }
    assert before == after
    payload = json.loads(out.read_text(encoding='utf-8'))
    assert 'versions' in payload
    for entry in payload['versions']:
        assert {'versionId', 'status', 'nodes', 'edges', 'groups'} <= set(
            entry
        )
