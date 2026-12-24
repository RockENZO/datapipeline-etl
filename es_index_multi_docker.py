import os
import json
import sys
import time
import logging
from elasticsearch import Elasticsearch, helpers

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Wait for Elasticsearch to be ready
def wait_for_elasticsearch():
    es_host = os.getenv('ELASTICSEARCH_HOST', 'localhost')
    es = Elasticsearch(hosts=[f"http://{es_host}:9200"], timeout=60)
    
    for i in range(30):
        try:
            if es.ping():
                logger.info("Elasticsearch is ready!")
                return es
        except Exception:
            pass
        if i < 29:
            logger.info(f"Waiting for Elasticsearch... (attempt {i+1}/30)")
            time.sleep(10)
    
    raise Exception("Elasticsearch is not available after 5 minutes")

# Initialize Elasticsearch client
es = None

# Define index mappings for different data types
index_mappings = {
    "building_complex_points": {
        "mappings": {
            "properties": {
                "geometry": {"type": "geo_point"},
                "properties": {
                    "type": "object",
                    "properties": {
                        "topoid": {"type": "integer"},
                        "generalname": {"type": "text"},
                        "alternativelabel": {"type": "text"},
                        "buildingcomplextype": {"type": "integer"},
                        "operationalstatus": {"type": "integer"},
                        "urbanity": {"type": "text"}
                    }
                }
            }
        }
    },
    "stairs": {
        "mappings": {
            "properties": {
                "geometry": {"type": "geo_point"},
                "properties": {
                    "type": "object",
                    "properties": {
                        "OBJECTID": {"type": "integer"},
                        "ID": {"type": "keyword"},
                        "Name": {"type": "text"},
                        "Address": {"type": "text"},
                        "Suburb": {"type": "text"},
                        "No_Steps": {"type": "integer"},
                        "HandRails": {"type": "keyword"},
                        "TGSI": {"type": "keyword"},
                        "StairNosingConstrastStrip": {"type": "keyword"},
                        "ClosestAlternateRoutes": {"type": "text"}
                    }
                }
            }
        }
    },
    "recreation_centres": {
        "mappings": {
            "properties": {
                "geometry": {"type": "geo_point"},
                "properties": {
                    "type": "object",
                    "properties": {
                        "FacilityID": {"type": "integer"},
                        "Name": {"type": "text"},
                        "Address": {"type": "text"},
                        "Suburb": {"type": "text"},
                        "URL": {"type": "keyword"},
                        "Hours": {"type": "text"},
                        "Transport": {"type": "text"}
                    }
                }
            }
        }
    },
    "library_details": {
        "mappings": {
            "properties": {
                "geometry": {"type": "geo_point"},
                "properties": {
                    "type": "object",
                    "properties": {
                        "FacilityID": {"type": "integer"},
                        "Name": {"type": "text"},
                        "Address": {"type": "text"},
                        "Suburb": {"type": "text"},
                        "URL": {"type": "keyword"},
                        "HoursWeekday": {"type": "text"},
                        "HoursWeekends": {"type": "text"},
                        "Transport": {"type": "text"},
                        "WheelchairAccess": {"type": "keyword"}
                    }
                }
            }
        }
    },
    "information_kiosks": {
        "mappings": {
            "properties": {
                "geometry": {"type": "geo_point"},
                "properties": {
                    "type": "object",
                    "properties": {
                        "OBJECTID": {"type": "integer"},
                        "CentreName": {"type": "text"},
                        "StreetAddress": {"type": "text"},
                        "Suburb": {"type": "text"},
                        "Phone": {"type": "keyword"}
                    }
                }
            }
        }
    },
    "nsw_ambulance_stations": {
        "mappings": {
            "properties": {
                "geometry": {"type": "geo_point"},
                "properties": {
                    "type": "object",
                    "properties": {
                        "topoid": {"type": "integer"},
                        "generalname": {"type": "text"},
                        "operationalstatus": {"type": "integer"},
                        "urbanity": {"type": "text"}
                    }
                }
            }
        }
    },
    "height_of_building": {
        "mappings": {
            "properties": {
                "geometry": {"type": "geo_shape"},
                "properties": {
                    "type": "object",
                    "properties": {
                        "topoid": {"type": "integer"},
                        "generalname": {"type": "text"},
                        "height": {"type": "float"},
                        "buildingcomplextype": {"type": "integer"}
                    }
                }
            }
        }
    },
    "business_rate_category": {
        "mappings": {
            "properties": {
                "geometry": {"type": "geo_shape"},
                "properties": {
                    "type": "object",
                    "properties": {
                        "OBJECTID": {"type": "integer"},
                        "BUS_VALUE": {"type": "keyword"},
                        "Shape__Area": {"type": "float"},
                        "Shape__Length": {"type": "float"}
                    }
                }
            }
        }
    },
    "free_15_minute_parking": {
        "mappings": {
            "properties": {
                "geometry": {"type": "geo_shape"},
                "properties": {
                    "type": "object",
                    "properties": {
                        "OBJECTID": {"type": "integer"},
                        "Street": {"type": "text"},
                        "Section": {"type": "text"},
                        "Suburb": {"type": "text"},
                        "ID": {"type": "integer"},
                        "Shape__Area": {"type": "float"},
                        "Shape__Length": {"type": "float"}
                    }
                }
            }
        }
    },
    "residential_waste_recovery": {
        "mappings": {
            "properties": {
                "geometry": {"type": "geo_shape"},
                "properties": {
                    "type": "object",
                    "properties": {
                        "OBJECTID": {"type": "integer"},
                        "All_": {"type": "text"},
                        "F2018_19": {"type": "float"},
                        "F2017_18": {"type": "float"},
                        "F2016_17": {"type": "float"},
                        "F2015_16": {"type": "float"}
                    }
                }
            }
        }
    },
    "ticket_parking_rates": {
        "mappings": {
            "properties": {
                "geometry": {"type": "geo_shape"},
                "properties": {
                    "type": "object",
                    "properties": {
                        "OBJECTID": {"type": "integer"},
                        "ID": {"type": "keyword"},
                        "PlanYear": {"type": "text"},
                        "Tariff1": {"type": "text"},
                        "Tariff2": {"type": "text"},
                        "Shape__Area": {"type": "float"},
                        "Shape__Length": {"type": "float"}
                    }
                }
            }
        }
    }
}

# Council exports whose records carry no coordinates (library opening hours, a recovery-rate time
# series). They are legitimately empty on a map, so they must not abort startup, but only while
# the file really holds records and none of them has a (possibly malformed) geometry.
NON_SPATIAL_DATASETS = {'library_details', 'residential_waste_recovery'}

def _is_coordinate(value, limit):
    """A finite number within +/-limit degrees (booleans and numeric strings are not coordinates)."""
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and -limit <= value <= limit)


def _position(coords):
    return (isinstance(coords, list) and len(coords) in (2, 3)
            and _is_coordinate(coords[0], 180) and _is_coordinate(coords[1], 90)
            and (len(coords) == 2 or _is_coordinate(coords[2], sys.float_info.max)))


def _ring(points):
    return (isinstance(points, list) and len(points) >= 4
            and all(_position(point) for point in points) and points[0] == points[-1])


def _polygon(rings):
    return isinstance(rings, list) and bool(rings) and all(_ring(ring) for ring in rings)


def process_geometry(geometry, mapping=None):
    """Process geometry based on type for Elasticsearch indexing."""
    if not isinstance(geometry, dict) or not geometry.get('coordinates'):
        return None

    geom_type = str(geometry.get('type') or '').lower()
    coords = geometry['coordinates']

    if geom_type == 'point' and mapping != 'geo_shape':
        # Point geometry: [lon, lat] or [lon, lat, elevation]. A null, non-numeric or out-of-range
        # coordinate (including swapped lat/lon) would make Elasticsearch reject the whole bulk
        # request for the dataset, so the row is treated as unusable geometry instead.
        if (isinstance(coords, list) and len(coords) >= 2
                and _is_coordinate(coords[0], 180) and _is_coordinate(coords[1], 90)):
            return {
                'lat': coords[1],
                'lon': coords[0]
            }
    elif mapping != 'geo_point' and isinstance(coords, list):
        if geom_type == 'linestring' and len(coords) >= 2 and all(_position(p) for p in coords):
            return geometry
        if geom_type == 'polygon' and _polygon(coords):
            return geometry
        if geom_type == 'multipolygon' and all(_polygon(poly) for poly in coords):
            return geometry

    return None

def index_dataset(index_name, file_path, id_field=None, data_path=None):
    """Index a dataset into Elasticsearch."""
    try:
        logger.info(f"Processing {index_name} from {file_path}")
        
        # Load data
        with open(file_path, 'r') as f:
            data = json.load(f)
        
        # Extract features from the data structure
        if data_path:
            # Handle nested data structures like BuildingComplexPoint_EPSG4326.json
            for path_part in data_path.split('.'):
                data = data.get(path_part, {})
            features = data.get('features', [])
        else:
            # Handle standard GeoJSON
            features = data.get('features', [])
        
        # Prepare documents for bulk indexing
        mapping = (index_mappings[index_name]["mappings"]["properties"]["geometry"]["type"]
                   if index_name in index_mappings else "geo_point")
        actions = []
        seen_ids = {}
        unusable_rows = []
        for row_number, feature in enumerate(features, start=1):
            source_geometry = feature.get('geometry')
            geometry = process_geometry(source_geometry, mapping)
            # These feeds contain searchable tables without mappable geometry.
            if geometry is None and (index_name not in NON_SPATIAL_DATASETS or source_geometry is not None):
                unusable_rows.append(row_number)
                continue

            # GeoJSON allows "properties": null; treat it like an empty attribute object.
            properties = feature.get('properties') or {}

            # Use the source ID; fall back to the row number only when it is missing or empty
            # (zero is a valid source ID).
            doc_id = properties.get(id_field) if id_field else None
            if doc_id is None or doc_id == '':
                doc_id = row_number

            # Elasticsearch document IDs are strings, including numeric source IDs.
            id_key = str(doc_id)
            if id_key in seen_ids:
                raise ValueError(
                    f"Duplicate document ID {id_key!r} in {index_name}: "
                    f"rows {seen_ids[id_key]} and {row_number}"
                )
            seen_ids[id_key] = row_number

            # Clean up properties for date fields if needed
            for key, value in properties.items():
                if isinstance(value, str) and '.' in value and key.endswith('date'):
                    properties[key] = value.split('.')[0]

            doc = {
                '_index': index_name,
                '_id': doc_id,
                '_source': {
                    'geometry': geometry,
                    'properties': properties
                }
            }
            actions.append(doc)
        
        if unusable_rows:
            shown = ", ".join(map(str, unusable_rows[:10])) + (" ..." if len(unusable_rows) > 10 else "")
            logger.warning(f"Skipped {len(unusable_rows)} row(s) in {index_name} without usable geometry: rows {shown}")

        if not actions:
            raise ValueError(f"No valid documents found for {index_name}")

        # Create index with mapping
        if index_name in index_mappings:
            es.indices.create(index=index_name, body=index_mappings[index_name], ignore=400)
        else:
            # Default mapping for unknown datasets
            default_mapping = {
                "mappings": {
                    "properties": {
                        "geometry": {"type": "geo_point"},
                        "properties": {"type": "object"}
                    }
                }
            }
            es.indices.create(index=index_name, body=default_mapping, ignore=400)

        helpers.bulk(es, actions, chunk_size=1000, refresh="wait_for")
        logger.info(f"Successfully indexed {len(actions)} documents to {index_name}")

    except Exception as e:
        logger.error(f"Error indexing {index_name}: {e}")
        raise

def alias_index(index_name, alias):
    """Let ``alias`` answer searches for ``index_name``, unless a real index already has that name."""
    if es.indices.exists(index=alias) and not es.indices.exists_alias(name=alias):
        logger.warning(f"Index {alias} already exists; it is searched instead of {index_name}")
        return
    es.indices.put_alias(index=index_name, name=alias)


def index_all_datasets():
    """Index all available datasets."""
    datasets = [
        ('building_complex_points', '/app/data/BuildingComplexPoint_EPSG4326.json', 'topoid', 'BuildingComplexPoint'),
        ('stairs', '/app/data/Stairs.geojson', 'OBJECTID', None),
        ('recreation_centres', '/app/data/Recreation_centres.geojson', 'OBJECTID', None),
        ('library_details', '/app/data/Library_details.geojson', 'FacilityID', None),
        ('information_kiosks', '/app/data/Information_kiosks.geojson', 'OBJECTID', None),
        ('nsw_ambulance_stations', '/app/data/NSW Ambulance Station_EPSG4326.json', 'topoid', 'NSW Ambulance Station'),
        ('height_of_building', '/app/data/Height of Building_EPSG4326.json', 'topoid', None),
        ('business_rate_category', '/app/data/Business_rate_category.geojson', 'OBJECTID', None),
        ('free_15_minute_parking', '/app/data/Free_15_minute_parking.geojson', 'OBJECTID', None),
        ('residential_waste_recovery', '/app/data/Residential_waste_recovery.geojson', 'OBJECTID', None),
        ('ticket_parking_rates', '/app/data/Ticket_parking_rates.geojson', 'OBJECTID', None)
    ]
    
    missing = [path for _, path, _, _ in datasets if not os.path.isfile(path)]
    if missing:
        raise FileNotFoundError("Required dataset files missing: " + ", ".join(missing))
    for index_name, file_path, id_field, data_path in datasets:
        if os.path.exists(file_path):
            index_dataset(index_name, file_path, id_field, data_path)
        else:
            logger.warning(f"File not found: {file_path}")
    # The map reads nsw_ambulance_stations; the dataset search API reads ambulance_stations.
    alias_index('nsw_ambulance_stations', 'ambulance_stations')

if __name__ == "__main__":
    es = wait_for_elasticsearch()
    logger.info("Starting multi-dataset indexing process...")
    index_all_datasets()
    logger.info("Multi-dataset indexing complete!")
