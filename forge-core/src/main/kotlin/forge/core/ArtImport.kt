package forge.core

import java.io.File
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.float
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.umamo.edit.atlas.withAtlasRepack
import org.umamo.edit.seed.HumanoidParameters
import org.umamo.format.art.LayerBlend
import org.umamo.format.art.LayerBounds
import org.umamo.format.art.LayerId
import org.umamo.format.art.LayerRaster
import org.umamo.format.art.SourceArt
import org.umamo.format.art.SourceGroup
import org.umamo.format.art.SourceLayer
import org.umamo.format.atlas.AtlasPackItem
import org.umamo.format.atlas.AtlasPackOptions
import org.umamo.format.atlas.AtlasPackSkipReason
import org.umamo.format.atlas.packAtlas
import org.umamo.format.png.PngCodec
import org.umamo.format.raster.RasterImage
import org.umamo.format.uma.textures.UmaPixelSource
import org.umamo.format.uma.textures.UmaRenderPagePixels
import org.umamo.interop.art.ArtSourceDescriptor
import org.umamo.interop.art.BirthMeshMode
import org.umamo.interop.art.BirthMesher
import org.umamo.interop.art.SourceArtImport
import org.umamo.interop.art.SourceArtImportOptions
import org.umamo.interop.art.mesh.ArtMeshPreset
import org.umamo.render.atlasCompositionOf
import org.umamo.render.atlasPlacementFromPack
import org.umamo.render.meshReserveByTile
import org.umamo.runtime.model.AtlasPage
import org.umamo.runtime.model.AtlasPlacement
import org.umamo.runtime.model.AtlasTileId
import org.umamo.runtime.model.RuntimeTarget

/** What an art import produced. */
@Serializable
data class ArtImportReport(
	val project: String,
	val layers: Int,
	val drawables: Int,
	val parts: Int,
	val parameters: Int,
	val totalVertices: Int,
	val atlasPages: List<String>,
	val notices: List<String>,
)

/** One layer of a Forge layers.json (the schema `model_import` writes for PSDs and `art_place_part` fills). */
private class ForgeLayer(
	override val id: LayerId,
	override val name: String,
	override val groupPath: String,
	override val order: Int,
	override val bounds: LayerBounds,
	override val opacity: Float,
	override val clipped: Boolean,
	override val blend: LayerBlend,
	override val visible: Boolean,
	private val png: File,
) : SourceLayer {
	override val raster: LayerRaster by lazy {
		val image = PngCodec.read(png.readBytes())
		LayerRaster(image.width, image.height, image.rgba)
	}
}

private class ForgeGroup(
	override val path: String,
	override val name: String,
	override val visible: Boolean,
	override val opacity: Float,
	override val clipped: Boolean,
	override val blend: LayerBlend,
	override val passThrough: Boolean,
) : SourceGroup

private class ForgeArt(override val layers: List<SourceLayer>, override val groups: List<SourceGroup>, override val widthPx: Int, override val heightPx: Int) : SourceArt

/**
 * Reads a layers.json into layered source art.  Draw order in the file runs back to front (higher
 * `order` = in front); source art runs top-most first, so the order is inverted here.
 *
 * @param File manifest The layers.json.
 * @return SourceArt The art.
 */
private fun readForgeArt(manifest: File): SourceArt {
	val root = Json.parseToJsonElement(manifest.readText()).jsonObject
	val directory = manifest.parentFile
	val entries = root["layers"]!!.jsonArray.map { it.jsonObject }.filter { it["png"]?.jsonPrimitive?.contentOrNull != null }
	val sorted = entries.sortedByDescending { it["order"]!!.jsonPrimitive.int }
	val layers =
		sorted.mapIndexed { index, entry ->
			val bounds = entry["bounds"]!!.jsonArray.map { it.jsonPrimitive.int }
			val name = entry["name"]!!.jsonPrimitive.content
			ForgeLayer(
				id = LayerId("forge:$name"),
				name = name,
				groupPath = entry["groupPath"]?.jsonPrimitive?.contentOrNull.orEmpty(),
				order = index,
				bounds = LayerBounds(bounds[0], bounds[1], bounds[2], bounds[3]),
				opacity = entry["opacity"]?.jsonPrimitive?.float ?: 1f,
				clipped = entry["clipped"]?.jsonPrimitive?.booleanOrNull ?: false,
				blend = blendOf(entry),
				visible = entry["visible"]?.jsonPrimitive?.booleanOrNull ?: true,
				png = File(directory, entry["png"]!!.jsonPrimitive.content),
			)
		}
	val groups =
		root["groups"]?.jsonArray.orEmpty().map { it.jsonObject }.map { group ->
			ForgeGroup(
				path = group["path"]!!.jsonPrimitive.content,
				name = group["name"]?.jsonPrimitive?.contentOrNull ?: group["path"]!!.jsonPrimitive.content.substringAfterLast('/'),
				visible = group["visible"]?.jsonPrimitive?.booleanOrNull ?: true,
				opacity = group["opacity"]?.jsonPrimitive?.float ?: 1f,
				clipped = group["clipped"]?.jsonPrimitive?.booleanOrNull ?: false,
				blend = blendOf(group),
				passThrough = group["passThrough"]?.jsonPrimitive?.booleanOrNull ?: true,
			)
		}

	return ForgeArt(layers, groups, root["width"]!!.jsonPrimitive.int, root["height"]!!.jsonPrimitive.int)
}

/**
 * A layer or group's blend mode by name, Normal when absent or unknown.
 *
 * @param JsonObject entry The layer or group.
 * @return LayerBlend The blend.
 */
private fun blendOf(entry: JsonObject): LayerBlend {
	val name = entry["blend"]?.jsonPrimitive?.contentOrNull ?: return LayerBlend.Normal

	return LayerBlend.entries.firstOrNull { it.name.equals(name, ignoreCase = true) } ?: LayerBlend.Normal
}

/**
 * Builds a project's puppet from its layered art set: one part per folder, one drawable per layer
 * meshed by the art mesher (`meshPreset`: standard, fine or coarse), the Cubism standard parameter
 * set, and an atlas packed with transparent gutters and no edge extrusion.  Replaces `puppet/`.
 *
 * @param File   projectDir The project.
 * @param String character  The art set under art/.
 * @param String meshPreset The art mesher preset.
 * @return ArtImportReport What was built.
 */
fun importArtSet(projectDir: File, character: String, meshPreset: String = "standard"): ArtImportReport {
	val project = ForgeProject(projectDir)
	val manifest = File(project.artDir, "$character/layers.json")
	require(manifest.isFile) { "No art set at ${manifest.path}" }
	val art = readForgeArt(manifest)
	val preset = ArtMeshPreset.entries.firstOrNull { it.key.equals(meshPreset, ignoreCase = true) }
		?: throw IllegalArgumentException("Unknown mesh preset '$meshPreset'; use ${ArtMeshPreset.entries.joinToString { it.key }}")
	val options = SourceArtImportOptions(parameters = HumanoidParameters.list, birthMesh = BirthMeshMode.Automatic(preset.settings))
	val imported = SourceArtImport.fromSourceArt(art, ArtSourceDescriptor(manifest.name, manifest.path, "forge"), options)
	val meshed = imported.withBirths(BirthMesher.resolveSequentially(imported.pendingBirths))
	val notices = meshed.notices.map { it.toString() }.toMutableList()

	// Atlas: transparent gutter only, no extrusion (design rule: code never synthesizes pixels).
	// Each tile reserves its mesh's footprint: the art mesher rings outside the opaque art, and a vertex
	// outside the page (UV outside 0..1) makes the Core's consistency check reject the moc.
	val reserves = meshReserveByTile(meshed.puppet)
	val items = meshed.rasterByTile.map { (tileId, raster) -> AtlasPackItem(tileId.raw, raster.width, raster.height, raster.rgba, reserves[tileId]) }
	var packOptions = AtlasPackOptions(maxPageSize = 4096, gutter = 2, extrude = 0)
	var packed = packAtlas(items, packOptions)

	if (packed.skipped.any { it.reason == AtlasPackSkipReason.LargerThanPage }) {
		packOptions = packOptions.copy(maxPageSize = 8192)
		packed = packAtlas(items, packOptions)
	}

	packed.skipped.forEach { skip -> notices.add("atlas: tile ${skip.key} not packed (${skip.reason})") }
	val pages = packed.pages.map { page -> AtlasPage(page.width, page.height) }
	val placementByKey = packed.placements.associateBy { it.key }
	val placements: Map<AtlasTileId, AtlasPlacement?> = meshed.puppet.atlas.tiles.associate { tile -> tile.id to placementByKey[tile.id.raw]?.let(::atlasPlacementFromPack) }
	val puppet = meshed.puppet.withAtlasRepack(pages, placements, atlasCompositionOf(packOptions)).copy(runtimeTarget = RuntimeTarget.Cubism50)

	val tilePngs = meshed.rasterByTile.entries.associate { (tileId, raster) -> tileId.raw to PngCodec.write(RasterImage(raster.width, raster.height, raster.rgba)) }
	writePuppet(project, puppet, UmaPixelSource({ id -> tilePngs[id] }, UmaRenderPagePixels.Derived, null))

	project.cubismDir.mkdirs()

	if (project.manifestFile() == null) {
		File(project.cubismDir, "$character.model3.json").writeText("""{"Version":3,"FileReferences":{"Moc":"$character.moc3","Textures":[]}}""")
	}

	return ArtImportReport(
		project = project.root.path,
		layers = art.layers.size,
		drawables = puppet.drawables.size,
		parts = puppet.parts.size,
		parameters = puppet.parameters.size,
		totalVertices = puppet.drawables.sumOf { it.mesh?.vertexCount ?: 0 },
		atlasPages = pages.map { "${it.width}x${it.height}" },
		notices = notices,
	)
}
