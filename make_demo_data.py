"""Create clearly labelled synthetic Sydney fixtures; never overwrite user data."""
import json
from pathlib import Path

FILES = [
    ('BuildingComplexPoint_EPSG4326.json', 'point', 'BuildingComplexPoint'),
    ('Stairs.geojson', 'point', None),
    ('Recreation_centres.geojson', 'point', None),
    ('Library_details.geojson', 'point', None),
    ('Information_kiosks.geojson', 'point', None),
    ('NSW Ambulance Station_EPSG4326.json', 'point', 'NSW Ambulance Station'),
    ('Height of Building_EPSG4326.json', 'polygon', None),
    ('Business_rate_category.geojson', 'polygon', None),
    ('Free_15_minute_parking.geojson', 'polygon', None),
    ('Residential_waste_recovery.geojson', 'polygon', None),
    ('Ticket_parking_rates.geojson', 'polygon', None),
]

def generate(directory=Path('data')):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    outputs = [directory / name for name, _, _ in FILES]
    if any(path.exists() or path.is_symlink() for path in outputs):
        raise FileExistsError('Demo inputs already exist. Use a fresh directory or retain your real data.')
    record_count = 0
    for name, kind, wrapper in FILES:
        geometry = {'type': 'Point', 'coordinates': [151.20, -33.86]} if kind == 'point' else {'type': 'Polygon', 'coordinates': [[[151.20,-33.86],[151.21,-33.86],[151.21,-33.85],[151.20,-33.85],[151.20,-33.86]]]}
        collection = {'type': 'FeatureCollection', 'features': [{'type': 'Feature', 'geometry': geometry, 'properties': {
            'OBJECTID': 1, 'topoid': 1, 'FacilityID': 1, 'Name': 'SYNTHETIC DEMO',
            'generalname': 'SYNTHETIC DEMO', 'CentreName': 'SYNTHETIC DEMO', 'StreetAddress': 'SYNTHETIC DEMO', 'All_': 'SYNTHETIC DEMO', 'BUS_VALUE': 'SYNTHETIC DEMO',
            'Street': 'SYNTHETIC DEMO', 'PlanYear': 'SYNTHETIC DEMO', 'source': 'synthetic fixture; not real infrastructure'}}]}
        if name in {'Library_details.geojson', 'Residential_waste_recovery.geojson'}:
            collection['features'].append({
                'type': 'Feature', 'geometry': None, 'properties': {
                    'OBJECTID': 2, 'FacilityID': 2, 'Name': 'NONSPATIAL FIXTURE',
                    'All_': 'NONSPATIAL FIXTURE', 'source': 'synthetic fixture; not real infrastructure',
                },
            })
        record_count += len(collection['features'])
        payload = {wrapper: collection} if wrapper else collection
        with (directory / name).open('x', encoding='utf-8') as output:
            output.write(json.dumps(payload, sort_keys=True) + '\n')
    print(f'Generated {record_count} synthetic demo records; these are not real city datasets.')

if __name__ == '__main__':
    generate()
