import os
from qgis.core import QgsApplication
from qgis.PyQt.QtGui import QIcon
from .sen2patches_algorithm import Sen2PatchesAlgorithm

class Sen2PatchesPlugin:
    def __init__(self, iface):
        self.iface = iface
        self.provider = None

    def initProcessing(self):
        from qgis.core import QgsProcessingProvider

        class Sen2PatchesProvider(QgsProcessingProvider):
            def id(self):
                return 'sen2patches'

            def name(self):
                return 'Sen2Patches'

            def icon(self):
                icon_path = os.path.join(os.path.dirname(__file__), 'icon.png')
                return QIcon(icon_path) if os.path.exists(icon_path) else QIcon()

            def loadAlgorithms(self):
                self.addAlgorithm(Sen2PatchesAlgorithm())

        self.provider = Sen2PatchesProvider()
        QgsApplication.processingRegistry().addProvider(self.provider)

    def initGui(self):
        self.initProcessing()

    def unload(self):
        if self.provider:
            QgsApplication.processingRegistry().removeProvider(self.provider)