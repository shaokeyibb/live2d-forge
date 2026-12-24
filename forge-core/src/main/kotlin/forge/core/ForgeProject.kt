package forge.core

import java.io.ByteArrayOutputStream
import java.io.File
import java.util.zip.CRC32
import java.util.zip.ZipEntry
import java.util.zip.ZipInputStream
import java.util.zip.ZipOutputStream

/**
 * The on-disk layout of a Forge project.
 *
 * ```
 * <root>/puppet/   the UMA document, unpacked: one file per archive entry
 * <root>/cubism/   standard Cubism JSON (model3, physics3, pose3, exp3, motion3, userdata3, ...)
 * <root>/art/      image assets
 * <root>/build/    compiler output
 * ```
 *
 * The model3.json under `cubism/` is the project's manifest: its basename names the build output,
 * and its file references point at the sidecars beside it.
 */
class ForgeProject(val root: File) {
	val puppetDir: File get() = File(root, "puppet")
	val cubismDir: File get() = File(root, "cubism")
	val artDir: File get() = File(root, "art")
	val buildDir: File get() = File(root, "build")

	/** The project's model3.json manifest, or null when the project has none yet. */
	fun manifestFile(): File? =
		cubismDir.listFiles { file -> file.name.endsWith(".model3.json", ignoreCase = true) }
			?.sortedBy { file -> file.name }
			?.firstOrNull()

	/** The basename every build artifact is named after. */
	fun basename(): String =
		manifestFile()?.name?.dropLast(".model3.json".length)
			?: root.name

	/**
	 * Replaces `puppet/` with the entries of a UMA archive.
	 *
	 * @param ByteArray umaBytes The archive.
	 */
	fun unpackPuppet(umaBytes: ByteArray) {
		puppetDir.deleteRecursively()
		puppetDir.mkdirs()
		ZipInputStream(umaBytes.inputStream()).use { zip ->
			while (true) {
				val entry = zip.nextEntry ?: break

				if (entry.isDirectory) {
					continue
				}

				val target = File(puppetDir, entry.name).canonicalFile
				require(target.path.startsWith(puppetDir.canonicalPath)) { "UMA entry escapes the puppet directory: ${entry.name}" }
				target.parentFile.mkdirs()
				target.writeBytes(zip.readBytes())
			}
		}
	}

	/**
	 * Packs `puppet/` back into a UMA archive: `mimetype` first and stored, `manifest.json` second,
	 * then every other file (UMA §2).
	 *
	 * @return ByteArray The archive.
	 */
	fun packPuppet(): ByteArray {
		require(puppetDir.isDirectory) { "No puppet directory at ${puppetDir.path}" }
		val files =
			puppetDir.walkTopDown().filter { file -> file.isFile }
				.map { file -> file.relativeTo(puppetDir).invariantSeparatorsPath to file }
				.toList()
		val ordered =
			files.sortedWith(
				compareBy<Pair<String, File>> { (path, _) ->
					when (path) {
						"mimetype" -> 0
						"manifest.json" -> 1
						else -> 2
					}
				}.thenBy { (path, _) -> path },
			)
		val output = ByteArrayOutputStream()
		ZipOutputStream(output).use { zip ->
			for ((path, file) in ordered) {
				val bytes = file.readBytes()
				val entry = ZipEntry(path)

				if (path == "mimetype") {
					val crc = CRC32().apply { update(bytes) }
					entry.method = ZipEntry.STORED
					entry.size = bytes.size.toLong()
					entry.compressedSize = bytes.size.toLong()
					entry.crc = crc.value
				}

				zip.putNextEntry(entry)
				zip.write(bytes)
				zip.closeEntry()
			}
		}

		return output.toByteArray()
	}
}
