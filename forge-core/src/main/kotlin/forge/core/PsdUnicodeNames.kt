package forge.core

import java.nio.ByteBuffer
import java.nio.ByteOrder

/**
 * The Unicode name and group path of each PSD layer, keyed by Umamo's layer id (`lyid:<n>`).
 *
 * Umamo's PSD reader decodes the legacy Pascal-string name as UTF-8, which garbles names written in
 * a legacy code page (GBK, Shift_JIS).  Photoshop also stores every name as UTF-16 in the `luni`
 * additional-layer-info block; this reads only that, plus `lyid` and `lsct`, to rebuild the true
 * names and folder paths.
 *
 * @property Map layerNames  Layer id to its Unicode name.
 * @property Map layerPaths  Layer id to its slash-joined Unicode folder path ("" at the root).
 * @property List groupPaths Every folder's Unicode path, top to bottom.
 */
class PsdUnicodeNames(val layerNames: Map<String, String>, val layerPaths: Map<String, String>, val groupPaths: List<String>)

private class PsdRecordNames(val name: String, val layerId: Int?, val sectionType: Int)

/**
 * Reads the Unicode names of a PSD, or null when the file is not a PSD this walker understands.
 *
 * @param ByteArray bytes The PSD file.
 * @return PsdUnicodeNames? The names.
 */
fun readPsdUnicodeNames(bytes: ByteArray): PsdUnicodeNames? =
	runCatching { readRecords(bytes) }.getOrNull()?.let(::namesOf)

/**
 * Walks the layer records of a PSD (PSD file format: header, color mode data, image resources, layer
 * and mask information).
 *
 * @param ByteArray bytes The PSD file.
 * @return List The records, in file order (bottom to top).
 */
private fun readRecords(bytes: ByteArray): List<PsdRecordNames> {
	val buffer = ByteBuffer.wrap(bytes).order(ByteOrder.BIG_ENDIAN)
	require(String(bytes, 0, 4, Charsets.US_ASCII) == "8BPS") { "not a PSD" }
	val isLarge = buffer.getShort(4).toInt() == 2
	buffer.position(26)
	buffer.position(buffer.position() + 4 + buffer.int) // color mode data
	buffer.position(buffer.position() + 4 + buffer.int) // image resources
	if (isLarge) buffer.long else buffer.int // layer and mask information length
	if (isLarge) buffer.long else buffer.int // layer info length
	val count = Math.abs(buffer.short.toInt())
	val records = ArrayList<PsdRecordNames>(count)

	for (recordIndex in 0 until count) {
		buffer.position(buffer.position() + 16) // bounds
		val channels = buffer.short.toInt() and 0xFFFF
		buffer.position(buffer.position() + channels * (if (isLarge) 10 else 6))
		buffer.position(buffer.position() + 12) // blend signature, blend key, opacity, clipping, flags, filler
		val extraLength = buffer.int
		val extraEnd = buffer.position() + extraLength
		buffer.position(buffer.position() + 4 + buffer.int) // layer mask data
		buffer.position(buffer.position() + 4 + buffer.int) // blending ranges
		val nameLength = buffer.get().toInt() and 0xFF
		val legacy = ByteArray(nameLength).also { buffer.get(it) }
		buffer.position(buffer.position() + ((4 - (1 + nameLength) % 4) % 4))
		var unicodeName: String? = null
		var layerId: Int? = null
		var sectionType = 0

		while (buffer.position() + 12 <= extraEnd) {
			val signature = String(bytes, buffer.position(), 4, Charsets.US_ASCII)

			if (signature != "8BIM" && signature != "8B64") {
				break
			}

			val key = String(bytes, buffer.position() + 4, 4, Charsets.US_ASCII)
			buffer.position(buffer.position() + 8)
			val blockLength = buffer.int
			val blockStart = buffer.position()

			when (key) {
				"luni" -> {
					val characters = buffer.getInt(blockStart)
					unicodeName = String(bytes, blockStart + 4, characters * 2, Charsets.UTF_16BE).trimEnd('\u0000')
				}
				"lyid" -> layerId = buffer.getInt(blockStart)
				"lsct" -> sectionType = buffer.getInt(blockStart)
			}

			buffer.position(blockStart + blockLength + (blockLength % 2))
		}

		buffer.position(extraEnd)
		records.add(PsdRecordNames(unicodeName ?: legacy.decodeToString(), layerId, sectionType))
	}

	return records
}

/**
 * Folds records into names and folder paths.  Records run bottom to top, so a folder's closing
 * divider (section type 3) comes first and its header (type 1 or 2) last; walking top to bottom
 * opens a folder at its header and closes it at its divider.
 *
 * @param List records The records in file order.
 * @return PsdUnicodeNames The names.
 */
private fun namesOf(records: List<PsdRecordNames>): PsdUnicodeNames {
	val names = HashMap<String, String>()
	val paths = HashMap<String, String>()
	val groups = ArrayList<String>()
	val stack = ArrayDeque<String>()

	for (record in records.asReversed()) {
		when (record.sectionType) {
			1, 2 -> {
				stack.addLast(record.name)
				groups.add(stack.joinToString("/"))
			}
			3 -> stack.removeLastOrNull()
			else -> {
				record.layerId?.let { id ->
					names["lyid:$id"] = record.name
					paths["lyid:$id"] = stack.joinToString("/")
				}
			}
		}
	}

	return PsdUnicodeNames(names, paths, groups)
}
