package forge.core

import java.io.File
import java.util.Locale
import kotlin.random.Random
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.umamo.format.cmo3.Cmo3
import org.umamo.format.moc3.Moc3
import org.umamo.format.uma.Uma
import org.umamo.interop.ExportReport
import org.umamo.interop.cmo3.export.Cmo3Conversion
import org.umamo.interop.cmo3.export.Cmo3PageImage
import org.umamo.interop.describeExportNotice
import org.umamo.interop.moc3.Moc3ExportOptions
import org.umamo.interop.moc3.Moc3Sidecars
import org.umamo.interop.uma.UmaDocumentBridge
import org.umamo.render.SourceArtRasters
import org.umamo.render.UndecodablePagePolicy
import org.umamo.render.buildPuppetTextures
import org.umamo.render.deriveAtlasTextures
import org.umamo.render.encodeAtlasPng
import org.umamo.render.withTexturePagesFrom
import org.umamo.runtime.model.PuppetModel
import org.umamo.runtime.model.RuntimeTarget
import org.umamo.runtime.model.unsupportedFeaturesInUse

/** What a build produced. */
@Serializable
data class BuildReport(
	val project: String,
	val basename: String,
	val runtimeTarget: String,
	val files: List<String>,
	val notices: List<String>,
	val unsupportedFeatures: List<String>,
)

/** Thrown when a build is refused; the message is meant for the host model. */
class BuildRefused(message: String) : Exception(message)

/**
 * Parses a runtime target name: an enum name (`Cubism50`) or a dotted version (`5.0`).
 *
 * @param String name The name.
 * @return RuntimeTarget The target.
 */
fun parseRuntimeTarget(name: String): RuntimeTarget {
	val normalized = name.trim()
	RuntimeTarget.entries.firstOrNull { target -> target.name.equals(normalized, ignoreCase = true) }?.let { return it }
	val compact = normalized.replace(".", "")

	return RuntimeTarget.entries.firstOrNull { target -> target.name == "Cubism$compact" }
		?: throw IllegalArgumentException("Unknown runtime target '$name'; use one of ${RuntimeTarget.entries.joinToString { it.name }}")
}

/**
 * Compiles a Forge project into `build/`: the moc3 family (moc3, model3.json, cdi3.json, textures,
 * and every sidecar the project's model3.json references) and, optionally, a cmo3.
 *
 * @param File           projectDir The project.
 * @param RuntimeTarget? target     Overrides the puppet's own runtime target when set.
 * @param Boolean        writeCmo3  Also writes `<basename>.cmo3`.
 * @param Boolean        exportHidden Writes hidden parts and drawables too; by default they are dropped
 *   as the official editor's bake does (hidden masks are kept).
 * @return BuildReport What was written.
 * @throws BuildRefused When the puppet uses features the target cannot represent.
 */
fun buildProject(projectDir: File, target: RuntimeTarget?, writeCmo3: Boolean, exportHidden: Boolean = false): BuildReport {
	val project = ForgeProject(projectDir)
	val document = Uma.read(project.packPuppet())
	val basename = project.basename()
	val decoded = UmaDocumentBridge.modelOf(document)
	// Forge projects target Cubism 5.0 (VTube Studio) unless the puppet or the caller says otherwise.
	val puppetTargeted =
		when {
			target != null -> decoded.copy(runtimeTarget = target)
			decoded.runtimeTarget == RuntimeTarget.NoTarget -> decoded.copy(runtimeTarget = RuntimeTarget.Cubism50)
			else -> decoded
		}
	val effectiveTarget = puppetTargeted.runtimeTarget
	val unsupported = puppetTargeted.unsupportedFeaturesInUse(effectiveTarget)

	if (unsupported.isNotEmpty()) {
		throw BuildRefused("The puppet uses features ${effectiveTarget.name} cannot represent: ${unsupported.joinToString()}")
	}

	val (puppet, pagePngs, drawablePages) = resolvePages(document, puppetTargeted)
	val pages =
		pagePngs.mapIndexed { pageIndex, png ->
			Moc3Sidecars.AtlasPage(String.format(Locale.ROOT, "%s.%d/texture_%02d.png", basename, pngWidth(png), pageIndex), png)
		}

	val manifestFile = project.manifestFile()
	val manifestText = manifestFile?.readText()
	val manifest = manifestText?.let { text -> Moc3.readModel3(text) }
	val sidecars = ArrayList<Moc3Sidecars.PassThroughSidecar>()
	val binaryFiles = ArrayList<String>()

	if (manifestText != null) {
		val references = Json.parseToJsonElement(manifestText).jsonObject["FileReferences"]?.jsonObject
		val single =
			mapOf(
				"Physics" to Moc3Sidecars.SidecarKind.Physics,
				"Pose" to Moc3Sidecars.SidecarKind.Pose,
				"UserData" to Moc3Sidecars.SidecarKind.UserData,
			)

		for ((key, kind) in single) {
			references?.get(key)?.jsonPrimitive?.contentOrNull?.let { reference ->
				sidecars.add(Moc3Sidecars.PassThroughSidecar(kind, reference, File(project.cubismDir, reference).readText()))
			}
		}

		for (reference in sidecarReferences(manifestText)) {
			val lower = reference.lowercase(Locale.ROOT)

			when {
				lower.endsWith(".exp3.json") -> sidecars.add(Moc3Sidecars.PassThroughSidecar(Moc3Sidecars.SidecarKind.Expression, reference, File(project.cubismDir, reference).readText()))
				lower.endsWith(".motion3.json") -> sidecars.add(Moc3Sidecars.PassThroughSidecar(Moc3Sidecars.SidecarKind.Motion, reference, File(project.cubismDir, reference).readText()))
				sidecars.none { sidecar -> sidecar.fileName == reference } -> binaryFiles.add(reference)
			}
		}
	}

	val options = Moc3ExportOptions(exportHiddenParts = exportHidden, exportHiddenDrawables = exportHidden)
	val bundle = Moc3Sidecars.bundle(puppet = puppet, basename = basename, pages = pages, sidecars = sidecars, source = manifest, options = options)
	project.buildDir.deleteRecursively()
	project.buildDir.mkdirs()
	val written = ArrayList<String>()

	for (file in bundle.files) {
		val target = File(project.buildDir, file.name)
		target.parentFile.mkdirs()
		target.writeBytes(if (file.name == bundle.mocFileName) withColorRowCounts(file.bytes) else file.bytes)
		written.add(file.name)
	}

	// Runtime configs that model3.json does not reference (VTube Studio's .vtube.json) ride along as is.
	project.cubismDir.listFiles { file -> file.name.endsWith(".vtube.json", ignoreCase = true) }?.forEach { file ->
		file.copyTo(File(project.buildDir, file.name), overwrite = true)
		written.add(file.name)
	}

	for (reference in binaryFiles) {
		val source = File(project.cubismDir, reference)

		if (source.isFile) {
			val target = File(project.buildDir, reference)
			target.parentFile.mkdirs()
			source.copyTo(target, overwrite = true)
			written.add(reference)
		}
	}

	val notices = ArrayList(noticeLines(bundle.report))

	if (writeCmo3) {
		val cmo3 =
			Cmo3Conversion.freshCmo3(
				puppet = puppet,
				pages = pagePngs.map { png -> Cmo3PageImage(pngBytes = png, width = pngWidth(png), height = pngHeight(png)) },
				pageIndexByDrawableId = drawablePages,
				modelName = basename,
				nowMillis = System.currentTimeMillis(),
				obfuscateKey = Random.nextInt(),
			)
		val cmo3File = File(project.buildDir, "$basename.cmo3")
		Cmo3.write(cmo3.model, cmo3File)
		written.add(cmo3File.name)
		notices.addAll(noticeLines(cmo3.report).map { line -> "cmo3: $line" })
	}

	return BuildReport(project.root.path, basename, effectiveTarget.name, written, notices, emptyList())
}

/**
 * The page images the build writes and the puppet with its drawables bound to them: the stored pages
 * when the document keeps them, otherwise pages composed from the atlas tiles.
 *
 * @param org.umamo.format.uma.UmaModel document The document.
 * @param PuppetModel                    puppet   The decoded puppet.
 * @return Triple The bound puppet, the page PNGs, and each drawable's page index.
 */
private fun resolvePages(document: org.umamo.format.uma.UmaModel, puppet: PuppetModel): Triple<PuppetModel, List<ByteArray>, Map<String, Int>> {
	val stored = UmaDocumentBridge.pagesOf(document)
	val pageSet = stored.pageSet

	if (pageSet != null) {
		val textures =
			buildPuppetTextures(pageSet.pageBytes, pageSet.atlasIndexByDrawableId, pageSet.premultipliedAlpha, UndecodablePagePolicy.Fail)
				?: throw BuildRefused("A stored texture page does not decode")

		return Triple(withTexturePagesFrom(puppet, textures), pageSet.pageBytes, pageSet.atlasIndexByDrawableId)
	}

	val derived =
		deriveAtlasTextures(puppet, SourceArtRasters.fromPng(stored.tilePng), premultipliedAlpha = false)
			?: throw BuildRefused("The puppet has no stored pages and its atlas tiles cannot be composed")
	val pngs = derived.atlases.map(::encodeAtlasPng)

	return Triple(withTexturePagesFrom(puppet, derived), pngs, derived.atlasIndexByDrawableId)
}

/** MOC3 §5.1: the header is 64 bytes, followed by the section offset table (one u32 per section). */
private const val MOC_SECTION_TABLE = 64

/** MOC3 §5.6: the multiply/screen color tables start at section 108 on v4+ (COLOR_MULTIPLY_R). */
private const val MOC_COLOR_MULTIPLY_R = 108

/**
 * The moc with CountInfo 23/24 (color table rows) filled in when the color tables are present but the
 * counts read zero.  Works around umamoorg/umamo#466 with the same row total the fix writes
 * (CountInfo 7 + 8 + 9, plus offscreen keyforms on v6): without blend shapes or offscreens Umamo leaves
 * the counts at zero, and the Core's consistency check rejects the file.  Only those two words change;
 * anything unexpected leaves the bytes untouched.
 *
 * @param ByteArray mocBytes The baked moc.
 * @return ByteArray The moc to write.
 */
internal fun withColorRowCounts(mocBytes: ByteArray): ByteArray {
	val buffer = java.nio.ByteBuffer.wrap(mocBytes).order(java.nio.ByteOrder.LITTLE_ENDIAN)
	val version = mocBytes[4].toInt()

	if (version < 4 || mocBytes[5].toInt() != 0) {
		return mocBytes
	}

	val countInfo = buffer.getInt(MOC_SECTION_TABLE)
	val colorStart = buffer.getInt(MOC_SECTION_TABLE + 4 * MOC_COLOR_MULTIPLY_R)
	val colorEnd = buffer.getInt(MOC_SECTION_TABLE + 4 * (MOC_COLOR_MULTIPLY_R + 1))
	val field = { index: Int -> buffer.getInt(countInfo + 4 * index) }

	if (field(23) != 0 || field(24) != 0 || colorStart <= 0 || colorEnd <= colorStart) {
		return mocBytes
	}

	val offscreenKeyforms = if (version >= 6) field(36) else 0
	val rows = field(7) + field(8) + field(9) + offscreenKeyforms

	if (rows <= 0 || rows * 4 > colorEnd - colorStart) {
		return mocBytes
	}

	val patched = mocBytes.copyOf()
	val out = java.nio.ByteBuffer.wrap(patched).order(java.nio.ByteOrder.LITTLE_ENDIAN)
	out.putInt(countInfo + 4 * 23, rows)
	out.putInt(countInfo + 4 * 24, rows)

	return patched
}

/**
 * Formats an export report's notices one per line.
 *
 * @param ExportReport report The report.
 * @return List<String> The lines.
 */
private fun noticeLines(report: ExportReport): List<String> = report.notices.map(::describeExportNotice)

/** The width field of a PNG's IHDR chunk. */
private fun pngWidth(png: ByteArray): Int = readBigEndianInt(png, 16)

/** The height field of a PNG's IHDR chunk. */
private fun pngHeight(png: ByteArray): Int = readBigEndianInt(png, 20)

/**
 * Reads a big-endian 32-bit integer.
 *
 * @param ByteArray bytes  The buffer.
 * @param Int       offset Where the integer starts.
 * @return Int The value.
 */
private fun readBigEndianInt(bytes: ByteArray, offset: Int): Int =
	((bytes[offset].toInt() and 0xFF) shl 24) or
		((bytes[offset + 1].toInt() and 0xFF) shl 16) or
		((bytes[offset + 2].toInt() and 0xFF) shl 8) or
		(bytes[offset + 3].toInt() and 0xFF)
