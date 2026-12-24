package forge.core

import java.io.File
import java.nio.file.Files
import kotlin.system.exitProcess
import kotlinx.serialization.Serializable
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.encodeToJsonElement
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import org.umamo.format.uma.Uma
import org.umamo.interop.EntityDiff
import org.umamo.interop.GlueDiff
import org.umamo.interop.diffPuppetModels
import org.umamo.interop.uma.UmaDocumentBridge
import org.umamo.runtime.model.PuppetModel

private val json = Json { prettyPrint = true; encodeDefaults = true }
private val compactJson = Json { encodeDefaults = true }

/** A semantic difference between two puppets, one line per changed entity. */
@Serializable
data class DiffReport(val identical: Boolean, val lines: List<String>)

private const val USAGE = """forge-core — Live2D Forge compiler

  import <model> <project-dir>        cmo3, moc3 or model3.json -> Forge project (unpacked UMA + Cubism JSON)
  build <project-dir> [--target=5.0] [--cmo3] [--export-hidden]
                                      Forge project -> build/ (moc3 family, optional cmo3);
                                      hidden parts/drawables are dropped unless --export-hidden
  art-import <project-dir> <character> [--mesh=standard|fine|coarse]
                                      art/<character>/layers.json -> puppet (standard parameters, auto mesh, atlas)
  diff <a> <b>                        semantic diff; each side is a project dir, cmo3, moc3 or model3.json
  serve                               line-delimited JSON-RPC on stdin/stdout:
                                      {"id":1,"method":"build","params":{"project":"...","target":"5.0","cmo3":true}}
"""

/**
 * Entry point.
 *
 * @param Array<String> args The command line.
 */
fun main(args: Array<String>) {
	if (args.isEmpty() || args[0] in setOf("help", "-h", "--help")) {
		print(USAGE)

		return
	}

	val flags = args.drop(1).filter { it.startsWith("--") }
	val positionals = args.drop(1).filterNot { it.startsWith("--") }
	val options = flags.associate { flag -> flag.removePrefix("--").substringBefore('=') to flag.substringAfter('=', "true") }

	try {
		val result: JsonElement =
			when (args[0]) {
				"import" -> {
					require(positionals.size == 2) { "usage: import <model> <project-dir>" }
					json.encodeToJsonElement(importModel(File(positionals[0]), File(positionals[1])))
				}

				"build" -> {
					require(positionals.size == 1) { "usage: build <project-dir> [--target=5.0] [--cmo3]" }
					json.encodeToJsonElement(buildProject(File(positionals[0]), options["target"]?.let(::parseRuntimeTarget), options["cmo3"] == "true", options["export-hidden"] == "true"))
				}

				"art-import" -> {
					require(positionals.size == 2) { "usage: art-import <project-dir> <character> [--mesh=standard]" }
					json.encodeToJsonElement(importArtSet(File(positionals[0]), positionals[1], options["mesh"] ?: "standard"))
				}

				"diff" -> {
					require(positionals.size == 2) { "usage: diff <a> <b>" }
					json.encodeToJsonElement(diff(File(positionals[0]), File(positionals[1])))
				}

				"serve" -> {
					serve()

					return
				}

				else -> throw IllegalArgumentException("unknown command '${args[0]}'\n$USAGE")
			}
		println(json.encodeToString(result))
	} catch (failure: Exception) {
		System.err.println("error: ${failure.message ?: failure::class.simpleName}")
		exitProcess(1)
	}
}

/**
 * Serves requests line by line until stdin closes.  Each request is one JSON object with `id`,
 * `method` and `params`; each response is one line with `id` and either `result` or `error`.
 */
private fun serve() {
	val reader = System.`in`.bufferedReader()

	while (true) {
		val line = reader.readLine() ?: break

		if (line.isBlank()) {
			continue
		}

		val response =
			try {
				val request = Json.parseToJsonElement(line).jsonObject
				val id = request["id"] ?: JsonPrimitive(null as String?)

				try {
					val result = dispatch(request["method"]?.jsonPrimitive?.contentOrNull.orEmpty(), request["params"]?.jsonObject ?: JsonObject(emptyMap()))
					buildJsonObject {
						put("id", id)
						put("result", result)
					}
				} catch (failure: Exception) {
					buildJsonObject {
						put("id", id)
						put("error", failure.message ?: failure::class.simpleName.orEmpty())
					}
				}
			} catch (failure: Exception) {
				buildJsonObject { put("error", "malformed request: ${failure.message}") }
			}
		println(compactJson.encodeToString(response))
		System.out.flush()
	}
}

/**
 * Runs one JSON-RPC method.
 *
 * @param String     method The method name.
 * @param JsonObject params The parameters.
 * @return JsonElement The result.
 */
private fun dispatch(method: String, params: JsonObject): JsonElement {
	fun string(name: String): String = params[name]?.jsonPrimitive?.contentOrNull ?: throw IllegalArgumentException("missing parameter '$name'")

	return when (method) {
		"import" -> compactJson.encodeToJsonElement(importModel(File(string("model")), File(string("project"))))
		"build" ->
			compactJson.encodeToJsonElement(
				buildProject(
					File(string("project")),
					params["target"]?.jsonPrimitive?.contentOrNull?.let(::parseRuntimeTarget),
					params["cmo3"]?.jsonPrimitive?.booleanOrNull ?: false,
					params["exportHidden"]?.jsonPrimitive?.booleanOrNull ?: false,
				),
			)
		"diff" -> compactJson.encodeToJsonElement(diff(File(string("a")), File(string("b"))))
		"rig" -> applyRigOperations(File(string("project")), params["operations"]?.jsonArray ?: throw IllegalArgumentException("missing parameter 'operations'"))
		"art-import" -> compactJson.encodeToJsonElement(importArtSet(File(string("project")), string("character"), params["mesh"]?.jsonPrimitive?.contentOrNull ?: "standard"))
		"ping" -> JsonPrimitive("pong")
		else -> throw IllegalArgumentException("unknown method '$method'")
	}
}

/**
 * Loads a puppet from a project directory or a model file.
 *
 * @param File source The project directory, cmo3, moc3 or model3.json.
 * @return PuppetModel The puppet.
 */
private fun loadPuppet(source: File): PuppetModel {
	if (source.isDirectory) {
		return UmaDocumentBridge.modelOf(Uma.read(ForgeProject(source).packPuppet()))
	}

	val scratch = Files.createTempDirectory("forge-diff").toFile()

	try {
		importModel(source, scratch)

		return UmaDocumentBridge.modelOf(Uma.read(ForgeProject(scratch).packPuppet()))
	} finally {
		scratch.deleteRecursively()
	}
}

/**
 * The semantic difference between two puppets.
 *
 * @param File first  The baseline.
 * @param File second The compared side.
 * @return DiffReport The difference.
 */
fun diff(first: File, second: File): DiffReport {
	val result = diffPuppetModels(loadPuppet(first), loadPuppet(second))

	if (result.isEmpty) {
		return DiffReport(true, emptyList())
	}

	val lines = ArrayList<String>()

	fun <TId, TField : Comparable<TField>> category(label: String, diffs: List<EntityDiff<TId, TField>>) {
		for (entityDiff in diffs) {
			lines.add(
				when (entityDiff) {
					is EntityDiff.Created -> "$label + ${entityDiff.id}"
					is EntityDiff.Deleted -> "$label - ${entityDiff.id}"
					is EntityDiff.Changed -> "$label ~ ${entityDiff.id} ${entityDiff.fields.sorted()}"
				},
			)
		}
	}

	category("parameter", result.parameters)
	category("parameterGroup", result.parameterGroups)
	category("part", result.parts)
	category("deformer", result.deformers)
	category("drawable", result.drawables)

	for (glueDiff in result.glues) {
		val key = "${glueDiff.meshA.raw}~${glueDiff.meshB.raw}#${glueDiff.ordinal}"
		lines.add(
			when (glueDiff) {
				is GlueDiff.Created -> "glue + $key"
				is GlueDiff.Deleted -> "glue - $key"
				is GlueDiff.Changed -> "glue ~ $key ${glueDiff.fields.sorted()}"
			},
		)
	}

	if (result.document.isNotEmpty()) {
		lines.add("document ~ ${result.document.sorted()}")
	}

	return DiffReport(false, lines)
}
