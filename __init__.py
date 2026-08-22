def classFactory(iface):
    from .plugin import Sen2PatchesPlugin
    return Sen2PatchesPlugin(iface)