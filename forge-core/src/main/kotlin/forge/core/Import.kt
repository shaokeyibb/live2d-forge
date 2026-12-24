package forge.core

import java.io.File
import java.util.Locale
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.umamo.format.FormatRegistry
import org.umamo.format.art.ArtReader
import org.umamo.format.art.SourceArt
import org.umamo.format.png.PngCodec
import org.umamo.format.raster.RasterImage
import org.umamo.format.cmo3.Cmo3
import org.umamo.format.cmo3.Cmo3Model
import org.umamo.format.cmo3.model.custom.CModelSource
import org.umamo.format.moc3.Moc3
import org.umamo.format.moc3.json.Model3Json
import org.umamo.format.uma.Uma
import org.umamo.format.uma.UmaModel
import org.umamo.format.uma.UmaWriterInfo
import org.umamo.format.uma.textures.UmaPixelSource
import org.umamo.format.uma.textures.UmaRenderPagePixels
import org.umamo.interop.cmo3.import.Cmo3Import
import org.umamo.interop.cmo3.import.cmo3AtlasPages
import org.umamo.interop.moc3.Moc3Sidecars
import org.umamo.interop.moc3.import.Moc3Import
import org.umamo.interop.uma.UmaDocumentBridge
import org.umamo.render.PuppetTextures
import org.umamo.render.UndecodablePagePolicy
import org.umamo.render.buildPuppetTextures
import org.umamo.render.restMeshesToCanvasSpace
import org.umamo.render.withTexturePagesFrom
import org.umamo.runtime.model.PuppetModel

val FORGE_WRITER = UmaWriterInfo("live2d-forge", "0.1.0")

/** What an import produced, reported back to the caller as JSON. */
@kotlinx.serialization.Serializable
data class ImportReport(
	val project: String,
	val source: String,
	val sourceKind: String,
	val basename: String,
	val copiedSidecars: List<String>,
	val warnings: List<String>,
)

/**
 * Imports a cmo3, a moc3 (or its model3.json), into a Forge project directory.
 *
 * @param File input      The model file.
 * @param File projectDir The project directory to create or overwrite.
 * @return ImportReport What was written.
 */
fun importModel(input: File, projectDir: File): ImportReport {
	require(input.isFile) { "No such file: ${input.path}" }
	val project = ForgeProject(projectDir)
	projectDir.mkdirs()

	return if (input.name.lowercase(Locale.ROOT).endsWith(".model3.json")) {
		importMoc3Family(input, project)
	} else {
		val bytes = input.readBytes()

		when (FormatRegistry.detect(bytes, input.name)) {
			Cmo3 -> importCmo3(input, Cmo3.read(bytes), project)
			Moc3 -> importMoc3Family(siblingManifest(input) ?: input, project)
			is ArtReader -> importArt(input, bytes, (FormatRegistry.detect(bytes, input.name) as ArtReader).read(bytes), project)
			else -> throw IllegalArgumentException("Unsupported format: ${input.name} (expected cmo3, moc3, model3.json, psd, clip or kra)")
		}
	}
}

/**
 * The model3.json beside a moc3 whose Moc reference names it, if any.
 *
 * @param File mocFile The moc3.
 * @return File? The manifest.
 */
private fun siblingManifest(mocFile: File): File? {
	val sibling = File(mocFile.parentFile, Moc3Sidecars.basenameFor(mocFile.name) + ".model3.json")

	if (sibling.isFile) {
		return sibling
	}

	return mocFile.parentFile?.listFiles { _, name -> name.lowercase(Locale.ROOT).endsWith(".model3.json") }
		?.firstOrNull { candidate -> runCatching { Moc3.readModel3(candidate.readText()).fileReferences.moc == mocFile.name }.getOrDefault(false) }
}

/**
 * Imports a moc3 family.  [entry] is either the model3.json or a bare moc3 with no manifest.
 *
 * @param File         entry   The manifest or the moc.
 * @param ForgeProject project The target project.
 * @return ImportReport What was written.
 */
private fun importMoc3Family(entry: File, project: ForgeProject): ImportReport {
	val warnings = ArrayList<String>()
	val isManifest = entry.name.lowercase(Locale.ROOT).endsWith(".model3.json")
	val manifest: Model3Json? = if (isManifest) Moc3.readModel3(entry.readText()) else null
	val familyDir = entry.absoluteFile.parentFile
	val mocFile = if (manifest != null) File(familyDir, manifest.fileReferences.moc) else entry
	require(mocFile.isFile) { "Missing moc3: ${mocFile.path}" }
	val basename = Moc3Sidecars.basenameFor(mocFile.name)
	val document = Moc3.read(mocFile.readBytes())
	val displayInfo =
		Moc3Sidecars.readDisplayInfo(
			manifest?.fileReferences?.displayInfo,
			basename,
			{ reference -> File(familyDir, reference).takeIf { file -> file.isFile }?.readBytes() },
		) { reference, failure -> warnings.add("ignored unparseable $reference: ${failure.message}") }

	if (displayInfo == null) {
		warnings.add("no cdi3.json: display names, parameter groups and linked parameters are not available")
	}

	val puppet = restMeshesToCanvasSpace(Moc3Import.fromMocDocument(document, displayInfo))
	val pagePngs =
		manifest?.fileReferences?.textures.orEmpty().mapNotNull { reference ->
			val file = File(familyDir, reference)

			if (!file.isFile) {
				warnings.add("missing texture $reference")
			}

			file.takeIf { it.isFile }?.readBytes()
		}
	val drawablePages = document.artMeshes.associate { artMesh -> artMesh.id to artMesh.textureIndex }
	writePuppet(project, puppet, UmaPixelSource({ null }, UmaRenderPagePixels.Stored(pagePngs, drawablePages), null))

	val copied = ArrayList<String>()
	project.cubismDir.deleteRecursively()
	project.cubismDir.mkdirs()

	if (manifest != null) {
		// The manifest is copied verbatim; every file it references keeps its relative path, so the
		// references stay valid under cubism/.  The cdi3 is not copied: display info lives in the puppet
		// and is regenerated on build.
		File(project.cubismDir, "$basename.model3.json").writeText(entry.readText())

		for (reference in sidecarReferences(entry.readText())) {
			val source = File(familyDir, reference)

			if (!source.isFile) {
				warnings.add("manifest references missing file $reference")
				continue
			}

			val target = File(project.cubismDir, reference)
			target.parentFile.mkdirs()
			source.copyTo(target, overwrite = true)
			copied.add(reference)
		}
	}

	familyDir.listFiles { file -> file.name.endsWith(".vtube.json", ignoreCase = true) }?.forEach { file ->
		file.copyTo(File(project.cubismDir, file.name), overwrite = true)
		copied.add(file.name)
	}

	return ImportReport(project.root.path, entry.path, "moc3", basename, copied, warnings)
}

/**
 * Imports a cmo3 editor document.
 *
 * @param File         input   The cmo3 file.
 * @param Cmo3Model    cmo3    The parsed document.
 * @param ForgeProject project The target project.
 * @return ImportReport What was written.
 */
private fun importCmo3(input: File, cmo3: Cmo3Model, project: ForgeProject): ImportReport {
	val warnings = ArrayList<String>()
	val root = cmo3.root as? CModelSource ?: throw IllegalArgumentException("The cmo3 has no model source")
	val imported = Cmo3Import.importModelSource(root)
	val pageSet = cmo3AtlasPages(root, imported.atlasIngest, cmo3::extractLayerPng)
	val textures =
		buildPuppetTextures(pageSet.pageBytes, pageSet.atlasIndexByDrawableId, pageSet.premultipliedAlpha, UndecodablePagePolicy.Skip)
			?: PuppetTextures(emptyList(), emptyMap(), pageSet.premultipliedAlpha)
	val puppet = withTexturePagesFrom(imported.puppet, textures)
	val tileResources = imported.atlasIngest.imageResourceByTile
	val tilePng: (String) -> ByteArray? = { tileId ->
		tileResources.entries.firstOrNull { (id, _) -> id.raw == tileId }?.value?.let(cmo3::extractLayerPng)
	}
	writePuppet(project, puppet, UmaPixelSource(tilePng, UmaRenderPagePixels.Stored(pageSet.pageBytes, pageSet.atlasIndexByDrawableId), null))

	val basename = input.name.removeSuffix(".cmo3")
	project.cubismDir.deleteRecursively()
	project.cubismDir.mkdirs()
	File(project.cubismDir, "$basename.model3.json").writeText(
		"""{"Version":3,"FileReferences":{"Moc":"$basename.moc3","Textures":[]}}""",
	)
	warnings.add("cmo3 carries no runtime sidecars: physics, expressions and motions must be authored under cubism/")

	return ImportReport(project.root.path, input.path, "cmo3", basename, emptyList(), warnings)
}

/** One layer of a layered artwork file, as written to layers.json. */
@kotlinx.serialization.Serializable
data class ArtLayerInfo(
	val order: Int,
	val name: String,
	val groupPath: String,
	val kind: String,
	val visible: Boolean,
	val opacity: Float,
	val blend: String,
	val clipped: Boolean,
	/** [left, top, width, height] in canvas pixels. */
	val bounds: List<Int>,
	val png: String?,
)

/** A group of a layered artwork file, as written to layers.json. */
@kotlinx.serialization.Serializable
data class ArtGroupInfo(val path: String, val name: String, val visible: Boolean, val opacity: Float, val blend: String, val clipped: Boolean, val passThrough: Boolean)

/** The layer structure of a layered artwork file. */
@kotlinx.serialization.Serializable
data class ArtLayersFile(val source: String, val width: Int, val height: Int, val groups: List<ArtGroupInfo>, val layers: List<ArtLayerInfo>)

/**
 * Imports layered artwork (PSD, CLIP, KRA) as a reference: art/<name>/layers.json with the layer and
 * group structure, and one PNG per raster layer holding exactly the layer's own pixels, cropped to its
 * bounds.  No rig is created.
 *
 * @param File         input   The artwork file.
 * @param ByteArray    bytes   The file contents.
 * @param SourceArt    art     The parsed artwork.
 * @param ForgeProject project The target project.
 * @return ImportReport What was written.
 */
private fun importArt(input: File, bytes: ByteArray, art: SourceArt, project: ForgeProject): ImportReport {
	// PSD names may be garbled by a legacy code page; the luni block holds the true ones.
	val unicode = if (input.extension.equals("psd", ignoreCase = true)) readPsdUnicodeNames(bytes) else null
	val name = input.nameWithoutExtension
	val directory = File(project.artDir, name)
	directory.deleteRecursively()
	directory.mkdirs()
	val layers =
		art.layers.mapIndexed { index, layer ->
			val raster = runCatching { layer.raster }.getOrNull()
			val pngName =
				raster?.takeIf { it.width > 0 && it.height > 0 }?.let {
					val file = String.format(java.util.Locale.ROOT, "%03d.png", index)
					File(directory, file).writeBytes(PngCodec.write(RasterImage(it.width, it.height, it.rgba)))
					file
				}
			ArtLayerInfo(
				// layers.json draws back to front (higher = in front); source art counts top-most first.
				order = art.layers.size - 1 - layer.order,
				name = unicode?.layerNames?.get(layer.id.raw) ?: layer.name,
				groupPath = unicode?.layerPaths?.get(layer.id.raw) ?: layer.groupPath,
				kind = layer.kind.name,
				visible = layer.visible,
				opacity = layer.opacity,
				blend = layer.blend.name,
				clipped = layer.clipped,
				bounds = listOf(layer.bounds.left, layer.bounds.top, layer.bounds.width, layer.bounds.height),
				png = pngName,
			)
		}
	val unicodeGroups = unicode?.groupPaths?.takeIf { paths -> paths.size == art.groups.size }
	val groups =
		art.groups.mapIndexed { index, group ->
			val path = unicodeGroups?.get(index) ?: group.path
			ArtGroupInfo(path, path.substringAfterLast('/'), group.visible, group.opacity, group.blend.name, group.clipped, group.passThrough)
		}
	val file = ArtLayersFile(input.path, art.widthPx, art.heightPx, groups, layers)
	File(directory, "layers.json").writeText(Json { prettyPrint = true }.encodeToString(ArtLayersFile.serializer(), file))

	return ImportReport(project.root.path, input.path, "artwork", name, layers.mapNotNull { it.png }.map { "art/$name/$it" }, emptyList())
}

/**
 * Saves [puppet] as a fresh UMA document and unpacks it into the project.
 *
 * @param ForgeProject   project The target project.
 * @param PuppetModel    puppet  The model.
 * @param UmaPixelSource pixels  The pixels the save writes.
 */
internal fun writePuppet(project: ForgeProject, puppet: PuppetModel, pixels: UmaPixelSource) {
	val document = UmaDocumentBridge.documentOf(UmaModel.create(FORGE_WRITER), puppet, pixels)
	project.unpackPuppet(Uma.write(document))
}

/**
 * Every sidecar file a model3.json references, relative to its directory: physics, pose, user data,
 * expressions, motions and their sounds.  The moc, textures and display info are not sidecars.
 *
 * @param String manifestText The model3.json text.
 * @return List<String> The references, without duplicates.
 */
internal fun sidecarReferences(manifestText: String): List<String> {
	val root = Json.parseToJsonElement(manifestText).jsonObject
	val references = root["FileReferences"]?.jsonObject ?: return emptyList()
	val result = LinkedHashSet<String>()

	for (key in listOf("Physics", "Pose", "UserData")) {
		references[key]?.jsonPrimitive?.contentOrNull?.let(result::add)
	}

	(references["Expressions"] as? JsonArray)?.forEach { expression ->
		expression.jsonObject["File"]?.jsonPrimitive?.contentOrNull?.let(result::add)
	}

	(references["Motions"] as? JsonObject)?.values?.forEach { group ->
		group.jsonArray.forEach { motion ->
			motion.jsonObject["File"]?.jsonPrimitive?.contentOrNull?.let(result::add)
			motion.jsonObject["Sound"]?.jsonPrimitive?.contentOrNull?.let(result::add)
		}
	}

	return result.toList()
}
