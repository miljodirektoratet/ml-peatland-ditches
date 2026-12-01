<!DOCTYPE qgis PUBLIC 'http://mrcc.com/qgis.dtd' 'SYSTEM'>
<qgis version="3.28.0-Firenze" styleCategories="Symbology">
  <pipe>
    <provider><resampling enabled="false" maxOversampling="2" zoomedInResamplingMethod="nearestNeighbour" zoomedOutResamplingMethod="nearestNeighbour"/></provider>
    <rasterrenderer type="singlebandpseudocolor" band="4" alphaBand="-1" opacity="1" nodataColor="" classificationMin="0" classificationMax="100">
      <rasterTransparency/><minMaxOrigin><limits>None</limits><extent>WholeRaster</extent><statAccuracy>Estimated</statAccuracy><cumulativeCutLower>0.02</cumulativeCutLower><cumulativeCutUpper>0.98</cumulativeCutUpper><stdDevFactor>2</stdDevFactor></minMaxOrigin>
      <rastershader><colorrampshader colorRampType="DISCRETE" classificationMode="1" clip="0" minimumValue="0" maximumValue="100" labelPrecision="0">
        <item value="0" color="#000000" alpha="0" label="ikke dekket"/>
        <item value="9" color="#8c510a" alpha="255" label="2006-2009"/>
        <item value="12" color="#bf812d" alpha="255" label="2010-2012"/>
        <item value="15" color="#dfc27d" alpha="255" label="2013-2015"/>
        <item value="17" color="#f6e8c3" alpha="255" label="2016-2017"/>
        <item value="19" color="#c7eae5" alpha="255" label="2018-2019"/>
        <item value="21" color="#80cdc1" alpha="255" label="2020-2021"/>
        <item value="23" color="#35978f" alpha="255" label="2022-2023"/>
        <item value="100" color="#01665e" alpha="255" label="2024-2025"/>
      </colorrampshader></rastershader>
    </rasterrenderer>
    <brightnesscontrast brightness="0" contrast="0" gamma="1"/>
    <huesaturation colorizeOn="0" colorizeRed="255" colorizeGreen="128" colorizeBlue="128" colorizeStrength="100" grayscaleMode="0" saturation="0" invertColors="0"/>
    <rasterresampler maxOversample="2"/>
    <resamplingStage>resamplingFilter</resamplingStage>
  </pipe>
  <blendMode>0</blendMode>
</qgis>
