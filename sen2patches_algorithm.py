import os
import csv
import numpy as np
import rasterio
from rasterio.warp import reproject, Resampling
from rasterio.transform import Affine
import certifi

os.environ["REQUESTS_CA_BUNDLE"] = certifi.where()
os.environ["SSL_CERT_FILE"] = certifi.where()
os.environ["CURL_CA_BUNDLE"] = certifi.where()

from qgis.core import (
    QgsProcessing,
    QgsProcessingAlgorithm,
    QgsProcessingParameterVectorLayer,
    QgsProcessingParameterEnum,
    QgsProcessingParameterNumber,
    QgsProcessingParameterFolderDestination,
    QgsProcessingParameterFileDestination,
    QgsProcessingParameterString,
    QgsProcessingException,
    QgsCoordinateTransform,
    QgsCoordinateReferenceSystem,
    QgsProject,
    QgsGeometry
)

try:
    import pystac_client
    import planetary_computer
    HAS_DEPENDENCIES = True
except ImportError:
    HAS_DEPENDENCIES = False


class Sen2PatchesAlgorithm(QgsProcessingAlgorithm):
    INPUT_LAYER = 'INPUT_LAYER'
    BANDS = 'BANDS'
    YEAR = 'YEAR'
    MONTHS = 'MONTHS'
    MAX_CLOUD = 'MAX_CLOUD'
    OUTPUT_FOLDER = 'OUTPUT_FOLDER'
    FILENAME_PATTERN = 'FILENAME_PATTERN'
    CSV_OUTPUT = 'CSV_OUTPUT'

    AVAILABLE_BANDS = [
        "B01", "B02", "B03", "B04", "B05", "B06", 
        "B07", "B08", "B8A", "B09", "B11", "B12"
    ]

    MONTH_NAMES = [
        "January", "February", "March", "April", "May", "June",
        "July", "August", "September", "October", "November", "December"
    ]

    MODE = "best_monthly"

    def flags(self):
        return super().flags() | QgsProcessingAlgorithm.FlagNoThreading

    def name(self):
        return 'sen2patches'

    def displayName(self):
        return 'Sen2Patches: Sentinel-2 Downloader'

    def group(self):
        return 'sen2patches'

    def groupId(self):
        return 'sen2patches'

    def createInstance(self):
        return Sen2PatchesAlgorithm()

    def initAlgorithm(self, config=None):
        self.addParameter(
            QgsProcessingParameterVectorLayer(
                self.INPUT_LAYER,
                'Input Polygon Layer',
                types=[QgsProcessing.TypeVectorPolygon]
            )
        )

        self.addParameter(
            QgsProcessingParameterEnum(
                self.BANDS,
                'Sentinel-2 Bands to Download',
                options=self.AVAILABLE_BANDS,
                allowMultiple=True,
                defaultValue=[1, 2, 3, 7]
            )
        )

        self.addParameter(
            QgsProcessingParameterNumber(
                self.YEAR, 'Year', QgsProcessingParameterNumber.Integer,
                defaultValue=2023, minValue=2015, maxValue=2030
            )
        )

        self.addParameter(
            QgsProcessingParameterEnum(
                self.MONTHS,
                'Target Months',
                options=self.MONTH_NAMES,
                allowMultiple=True,
                defaultValue=[5]
            )
        )

        cloud_param = QgsProcessingParameterNumber(
            self.MAX_CLOUD,
            'Max Scene Cloud Cover (%)',
            type=QgsProcessingParameterNumber.Integer,
            defaultValue=30,
            minValue=0,
            maxValue=100
        )
        cloud_param.setMetadata({'widget_wrapper': {'value_as_slider': True}})
        self.addParameter(cloud_param)

        self.addParameter(
            QgsProcessingParameterFolderDestination(
                self.OUTPUT_FOLDER, 'Output Directory for Images'
            )
        )

        self.addParameter(
            QgsProcessingParameterString(
                self.FILENAME_PATTERN, 'Filename Prefix/Pattern',
                defaultValue='patch'
            )
        )

        self.addParameter(
            QgsProcessingParameterFileDestination(
                self.CSV_OUTPUT, 'Metadata CSV Path', fileFilter='CSV (*.csv)',
                defaultValue=f"{self.MODE}.csv"
            )
        )

    def processAlgorithm(self, parameters, context, feedback):
        if not HAS_DEPENDENCIES:
            raise QgsProcessingException(
                "Required Python packages are missing!\n"
                "Please run OSGeo4W Shell as Admin and execute:\n"
                "python-qgis -m pip install pystac-client planetary-computer rasterio"
            )

        layer = self.parameterAsVectorLayer(parameters, self.INPUT_LAYER, context)
        selected_band_indices = self.parameterAsEnums(parameters, self.BANDS, context)
        selected_bands = [self.AVAILABLE_BANDS[i] for i in selected_band_indices]

        selected_month_indices = self.parameterAsEnums(parameters, self.MONTHS, context)
        selected_months = [i + 1 for i in selected_month_indices]

        if not selected_months:
            raise QgsProcessingException("At least one month must be selected.")

        year = self.parameterAsInt(parameters, self.YEAR, context)
        max_cloud = self.parameterAsInt(parameters, self.MAX_CLOUD, context)
        base_out_folder = self.parameterAsString(parameters, self.OUTPUT_FOLDER, context)
        file_pattern = self.parameterAsString(parameters, self.FILENAME_PATTERN, context)
        csv_path = self.parameterAsString(parameters, self.CSV_OUTPUT, context)

        if not layer:
            raise QgsProcessingException('Invalid vector layer input.')

        if not os.path.isabs(csv_path):
            csv_path = os.path.join(base_out_folder, csv_path)

        csv_dir = os.path.dirname(csv_path)
        if csv_dir:
            os.makedirs(csv_dir, exist_ok=True)

        layer_crs = layer.crs()
        wgs84_crs = QgsCoordinateReferenceSystem('EPSG:4326')
        transform_to_wgs = QgsCoordinateTransform(layer_crs, wgs84_crs, QgsProject.instance())

        catalog = pystac_client.Client.open("https://planetarycomputer.microsoft.com/api/stac/v1")

        with open(csv_path, mode='w', newline='', encoding='utf-8') as f:
            writer = csv.writer(f)
            writer.writerow([
                "feature_fid", "target_year", "target_month", "image_filename", 
                "scene_id", "acquisition_date", "scene_cloud_cover_%"
            ])

            features = list(layer.getFeatures())
            total_tasks = len(features) * len(selected_months)
            task_count = 0

            for feature in features:
                if feedback.isCanceled():
                    break

                fid = feature.id()
                geom = feature.geometry()
                rect = geom.boundingBox()

                geom_wgs = QgsGeometry(geom)
                geom_wgs.transform(transform_to_wgs)
                wgs_bbox = geom_wgs.boundingBox().toRectF().getCoords()
                stac_bbox = [wgs_bbox[0], wgs_bbox[1], wgs_bbox[2], wgs_bbox[3]]

                pixel_size = 10.0
                xmin, ymin, xmax, ymax = rect.xMinimum(), rect.yMinimum(), rect.xMaximum(), rect.yMaximum()
                width_px = int(np.ceil((xmax - xmin) / pixel_size))
                height_px = int(np.ceil((ymax - ymin) / pixel_size))

                tile_transform = Affine(pixel_size, 0, xmin, 0, -pixel_size, ymax)

                for month in selected_months:
                    if feedback.isCanceled():
                        break

                    month_str = f"{month:02d}"
                    month_out_folder = os.path.join(base_out_folder, self.MODE, month_str)
                    os.makedirs(month_out_folder, exist_ok=True)

                    datetime_range = f"{year}-{month_str}-01/{year}-{month_str}-28"

                    search = catalog.search(
                        collections=["sentinel-2-l2a"],
                        bbox=stac_bbox,
                        datetime=datetime_range,
                        query={"eo:cloud_cover": {"lt": max_cloud}}
                    )
                    items = [planetary_computer.sign(item) for item in search.get_items()]

                    if not items:
                        feedback.pushWarning(f"No scene found for FID: {fid}, Month: {month_str}")
                        task_count += 1
                        feedback.setProgress(int((task_count / total_tasks) * 100))
                        continue

                    best_item = min(items, key=lambda x: x.properties.get("eo:cloud_cover", 100.0))

                    band_stack = []
                    for band_name in selected_bands:
                        if band_name not in best_item.assets:
                            continue

                        asset_href = best_item.assets[band_name].href
                        with rasterio.open(asset_href) as src:
                            band_arr = np.zeros((height_px, width_px), dtype="uint16")
                            reproject(
                                source=rasterio.band(src, 1),
                                destination=band_arr,
                                src_transform=src.transform,
                                src_crs=src.crs.to_string(),
                                dst_transform=tile_transform,
                                dst_crs=layer_crs.toWkt(),
                                resampling=Resampling.bilinear,
                                init_dest_nodata=True,
                                dst_nodata=0
                            )
                            band_stack.append(band_arr)

                    if not band_stack:
                        task_count += 1
                        continue

                    output_stack = np.stack(band_stack)
                    
                    out_filename = f"{file_pattern}_{fid}.tif"
                    out_filepath = os.path.join(month_out_folder, out_filename)

                    with rasterio.open(
                        out_filepath, "w",
                        driver="GTiff",
                        height=height_px,
                        width=width_px,
                        count=len(selected_bands),
                        dtype="uint16",
                        crs=layer_crs.toWkt(),
                        transform=tile_transform,
                        compress="LZW",
                        nodata=0
                    ) as dst:
                        dst.write(output_stack)
                        for idx_b, b_name in enumerate(selected_bands, start=1):
                            dst.set_band_description(idx_b, b_name)

                    writer.writerow([
                        fid, year, month, os.path.join(self.MODE, month_str, out_filename), 
                        best_item.id, 
                        best_item.datetime.strftime("%Y-%m-%d"), 
                        f"{best_item.properties.get('eo:cloud_cover', 0):.2f}"
                    ])

                    task_count += 1
                    feedback.setProgress(int((task_count / total_tasks) * 100))

        return {self.OUTPUT_FOLDER: base_out_folder, self.CSV_OUTPUT: csv_path}