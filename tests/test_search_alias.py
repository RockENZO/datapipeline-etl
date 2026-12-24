"""The dataset search API and the Compose indexer must agree on index names."""
import unittest
from unittest.mock import Mock, patch

import es_index_multi_docker as indexer
import es_search_api


def index_everything(client):
    with patch.object(indexer, "es", client), patch.object(indexer, "index_dataset") as index_dataset, \
            patch.object(indexer.os.path, "isfile", return_value=True), \
            patch.object(indexer.os.path, "exists", return_value=True):
        indexer.index_all_datasets()
    return {call.args[0] for call in index_dataset.call_args_list}


def client(index_exists, alias_exists):
    return Mock(indices=Mock(exists=Mock(return_value=index_exists), exists_alias=Mock(return_value=alias_exists)))


class SearchAliasTests(unittest.TestCase):
    def test_every_indexed_dataset_is_reachable_through_the_search_api(self):
        es = client(index_exists=False, alias_exists=False)
        names = index_everything(es)
        aliases = {call.kwargs["name"]: call.kwargs["index"] for call in es.indices.put_alias.call_args_list}
        self.assertEqual(aliases, {"ambulance_stations": "nsw_ambulance_stations"})
        searched = {aliases.get(spec.index, spec.index) for spec in es_search_api.SEARCHES}
        self.assertEqual(names - searched, set())

    def test_alias_is_set_again_on_a_later_run(self):
        es = client(index_exists=True, alias_exists=True)
        index_everything(es)
        es.indices.put_alias.assert_called_once()

    def test_a_real_index_with_the_alias_name_is_left_alone(self):
        # es_index.py creates ambulance_stations as an index; Elasticsearch refuses an alias with that name.
        es = client(index_exists=True, alias_exists=False)
        with self.assertLogs("es_index_multi_docker", level="WARNING"):
            index_everything(es)
        es.indices.put_alias.assert_not_called()


if __name__ == "__main__":
    unittest.main()
