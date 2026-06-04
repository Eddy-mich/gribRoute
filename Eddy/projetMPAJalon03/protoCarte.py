from flask import Flask, jsonify, render_template_string, request, Response
import geopandas as gpd
from sqlalchemy import create_engine
import math
import time
from flask_cors import CORS
from shapely.geometry import box
import json

bbox_cache = {}  



app = Flask(__name__)
CORS(app)

# Paramètres de connexion à PostgreSQL/PostGIS
#host = "localhost"
#dbname = "tuiles_vec"
#user = "postgres"
#password = "postgres"
connection_string = "postgresql://postgres:postgres@127.0.0.1:5433/tuiles_vec"
engine = create_engine(connection_string)

# Définition des seuils de distance pour les tables
DISTANCE_TABLE = [
    (1000000, "simplifie_1000km"),
    (500000, "simplifie_500km"),
    (100000, "simplifie_100km"),
    (50000, "simplifie_50km"),
    (10000, "simplifie_10km"),
    (5000, "simplifie_5km"),
    (2000, "simplifie_2km"),
    (1000, "simplifie_1km"),
    (500, "simplifie_500m"),
    (100, "simplifie_100m"),
    (50, "simplifie_50m"),
    (10, "simplifie_10m"),
    (5, "simplifie_5m"),
    (1, "simplifie_1m"),
    (0.5, "lines")
]


def zoom_to_distance(zoom_level, screen_width, lat):
    """ 
    Calcule la distance visible en fonction du zoom, de la largeur de l'écran et de la latitude.
    
    La résolution en mètres par pixel est calculée en tenant compte de la courbure de la Terre.
    """
    EARTH_CIRCUMFERENCE = 40000000  # Circonférence équatoriale de la Terre en mètres
    TILE_SIZE = 256  # Taille d'une tuile en pixels
    num_tiles = 2 ** zoom_level  # Nombre de tuiles à ce niveau de zoom
    meters_per_pixel = (EARTH_CIRCUMFERENCE * math.cos(math.radians(lat))) / (num_tiles * TILE_SIZE) 
    # ajuste la résolution selon la latitude car la distance entre les méridiens diminue en s'éloignant de l'équateur.
    
    reference_width = 1920  
    adjusted_distance = meters_per_pixel * screen_width  # Ajustement selon la largeur de l'écran

    print(f"Zoom: {zoom_level}, Distance: {adjusted_distance:.2f} m, Écran: {screen_width}px, Latitude: {lat}")
    return adjusted_distance


def get_table_for_distance(distance):
    """ Retourne la table appropriée selon la distance. """
    for table_dist, table in DISTANCE_TABLE:
        if distance >= table_dist:
            return table
    return "lines"  

def get_postgis_data_for_zoom(zoom_level, screen_width, bbox):
    start_time = time.time()
    try:
        # Forcer les zooms 0 et 1 à se comporter comme le zoom 2
        if zoom_level in [0, 1]:
            print("Zoom 0 ou 1 détecté, utilisation de la logique de zoom 2.")
            zoom_level = 2

        minx, miny, maxx, maxy = bbox
        lat_moy = (miny + maxy) / 2

        largeur_reelle_m = (maxx - minx) * math.cos(math.radians(lat_moy)) * 60 * 1852
        resolution_mpp = largeur_reelle_m / screen_width


        print(f"Latitude moyenne : {lat_moy}")
        print(f"Largeur réelle (m) : {largeur_reelle_m:.2f}")
        print(f"Résolution (m/pixel) : {resolution_mpp:.2f}")

        table_name = get_table_for_distance(resolution_mpp)

        bbox_key = tuple(round(v, 4) for v in bbox)
        if bbox_key in bbox_cache:
            print(" → Données récupérées depuis le cache !")
            return bbox_cache[bbox_key]

        print(f" Utilisation de la table : {table_name}")

        sql = f"""
            SELECT gid,geom FROM {table_name}
            WHERE ST_Intersects(geom, ST_MakeEnvelope({minx}, {miny}, {maxx}, {maxy}, 4326))
        """
        
        gdf = gpd.read_postgis(sql, engine, geom_col="geom")

        if gdf.crs and gdf.crs.to_string() != "EPSG:4326":
            print(f" Transformation des données en EPSG:4326 depuis {gdf.crs}")
            gdf = gdf.to_crs(epsg=4326)

        end_time = time.time()
        loading_time = end_time - start_time
        print(f" Temps de chargement des données : {loading_time:.2f} secondes")
        print(f" Nombre de lignes reçues : {len(gdf)}")

        if not gdf.empty:
            bbox_cache[bbox_key] = (gdf, table_name)

        return gdf, table_name if not gdf.empty else (None, None)

    except Exception as e:
        end_time = time.time()
        loading_time = end_time - start_time
        print(f" Erreur lors du chargement des données : {e}")
        print(f" Temps écoulé avant l'erreur : {loading_time:.2f} secondes")
        return None, None





@app.route("/")
def map_view():
    return render_template_string("""
        <!DOCTYPE html>
        <html>
        <head>
            <title>Carte interactive</title>
            <meta name="viewport" content="width=device-width, initial-scale=1.0">
            <link rel="stylesheet" href="https://unpkg.com/leaflet/dist/leaflet.css" />
            <script src="https://unpkg.com/leaflet/dist/leaflet.js"></script>
            <script src="https://code.jquery.com/jquery-3.6.0.min.js"></script>
            <style>
                 html, body {
                    margin: 0;
                    padding: 0;
                    height: 100%;
                    width: 100%;
                }
                #map {
                    position: absolute;
                    top: 0;
                    left: 0;
                    right: 0;
                    bottom: 0;
                    height: 100%;
                    width: 100%;
                }
                #zoom-level {
                    position: absolute;
                    top: 10px;
                    right: 10px;
                    background: rgba(255, 255, 255, 0.8);
                    padding: 8px;
                    font-size: 14px;
                    font-weight: bold;
                    border-radius: 4px;
                    z-index: 1000;
                }
            </style>
        </head>
        <body>
            <div id="map"></div>
            <div id="zoom-level">Zoom: 3</div>

           <script>
                var map = L.map('map', {
                center: [0,0],
                zoom: 3, 
                minZoom: 3,
                maxZoom: 19
            });

            L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
                maxZoom: 19,
                attribution: '© OpenStreetMap'
            }).addTo(map);




                var geoJsonLayer = null;
                var currentBbox = "";

                function updateZoomLevel() {
                    document.getElementById('zoom-level').innerText = "Zoom: " + (map.getZoom() - 3);
                }

                function loadGeoJson() {
                    var zoomLevel = map.getZoom();
                    var screenWidth = window.innerWidth;
                    var bounds = map.getBounds();
                    var newBbox = bounds.getWest() + "," + bounds.getSouth() + "," + bounds.getEast() + "," + bounds.getNorth();

                    if (newBbox === currentBbox) {
                        console.log(" Aucune modification de la zone, pas de nouvelle requête.");
                        return;
                    }
                    
                    currentBbox = newBbox;
                    console.log(` Chargement des données pour BBOX: ${currentBbox}`);

                    fetch(`/data?zoom=${zoomLevel}&screen_width=${screenWidth}&bbox=${currentBbox}`)
                        .then(response => response.json())
                        .then(response => {
                            if (!response.data || response.data === "{}") {
                                console.warn(" Aucune donnée reçue !");
                                return;
                            }

                            if (geoJsonLayer) {
                                map.removeLayer(geoJsonLayer);
                            }

                            geoJsonLayer = L.geoJson(JSON.parse(response.data), {
                                style: { color: 'black', weight: 0.8 }
                            }).addTo(map);

                            console.log(` Données chargées depuis la table: ${response.table}`);
                        })
                        .catch(error => console.error(' Erreur lors du chargement des données:', error));
                }

                loadGeoJson();

                map.on('moveend', loadGeoJson);
                map.on('zoomend', function() {
                    loadGeoJson();
                    updateZoomLevel();
                });

                updateZoomLevel();
            </script>

        </body>
        </html>
    """)

@app.route("/data")
def get_geojson():
    try:
        zoom_level = int(request.args.get("zoom", 0))  
        screen_width = int(request.args.get("screen_width", 1920))

        
        bbox_str = request.args.get("bbox", "")
        bbox = [float(coord) for coord in bbox_str.split(",")]

        if len(bbox) != 4:
            raise ValueError(" La bbox doit contenir exactement 4 valeurs.")

        gdf, table_name = get_postgis_data_for_zoom(zoom_level, screen_width, bbox)
        
        if gdf is None or gdf.empty:
            return jsonify({"data": {}, "table": None})

        return jsonify({"data": gdf.to_json(), "table": table_name})

    except Exception as e:
        print(f" Erreur dans /data : {e}")
        return jsonify({"error": str(e)}), 500


@app.route("/coastline")
def coastline():
    zoom_level = int(request.args.get("zoom", 0))
    screen_width = int(request.args.get("screen_width", 1920))

    bbox_str = request.args.get("bbox", "")
    bbox = [float(coord) for coord in bbox_str.split(",")]
    if len(bbox) != 4:
        return jsonify({"error": "bbox must have 4 values"}), 400

    gdf, table_name = get_postgis_data_for_zoom(zoom_level, screen_width, bbox)
    if gdf is None or gdf.empty:
        return Response(status=204)

    geojson_str = gdf.to_json()           # string
    geojson_obj = json.loads(geojson_str) # dict

    # Optionnel: tu peux ajouter la table dans les properties globales si tu veux
    return jsonify(geojson_obj)


if __name__ == "__main__":
    app.run(debug=True)
