// C ABI of the openNURBS (.3dm) plugin, libchudware_3dm.{dll,so,dylib}.
//
// openNURBS's static initialisation enumerates every installed font (ON_Font::Default ->
// DirectWrite on Windows), which used to run under the loader lock on EVERY libchudware
// load. The .3dm reader/writer therefore lives in its own shared module, built from
// core/doc/formats_3dm_plugin.cpp, that doc/formats.cpp loads from beside the engine on the
// first .3dm import or export. Only plain C types cross the boundary; everything the
// plugin allocates is released by chudware_3dm_free, so the two modules never share a heap.
#pragma once

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

// Bumped whenever a struct layout or function signature below changes; the engine
// refuses a plugin reporting a different value.
#define CHUDWARE_3DM_ABI_VERSION 1

// Status codes in chudware_3dm_result::status.
#define CHUDWARE_3DM_OK 0
#define CHUDWARE_3DM_READ_FAILED 1   // ONX_Model::Read returned false
#define CHUDWARE_3DM_WRITE_FAILED 2  // ONX_Model::Write returned false
#define CHUDWARE_3DM_INTERNAL 3      // exception inside the plugin; see `error`

// One named mesh. Vertices are float32 exactly as stored in ON_Mesh::m_V; triangles are
// uint32 vertex indices, quads already split into (a,b,c) + (a,c,d).
typedef struct chudware_3dm_mesh {
    const char* name;  // UTF-8, `name_len` bytes, not necessarily NUL-terminated
    uint64_t name_len; // 0 when the object carries no name
    const float* verts;
    uint64_t vertex_count;    // verts holds 3 * vertex_count floats
    const uint32_t* tris;
    uint64_t triangle_count;  // tris holds 3 * triangle_count indices
} chudware_3dm_mesh;

typedef struct chudware_3dm_result {
    int32_t status;              // CHUDWARE_3DM_*
    const char* error;           // NUL-terminated detail for CHUDWARE_3DM_INTERNAL, else NULL
    uint64_t mesh_count;         // read only: meshes in model-component order
    const chudware_3dm_mesh* meshes;
} chudware_3dm_result;

typedef int32_t (*chudware_3dm_abi_version_fn)(void);
// Read every mesh-bearing object of a .3dm (path in the engine's narrow encoding, passed
// to ONX_Model::Read unchanged). Returns NULL only when allocation fails.
typedef chudware_3dm_result* (*chudware_3dm_read_fn)(const char* path);
// Write each mesh as one named ON_Mesh object (archive version 0).
typedef chudware_3dm_result* (*chudware_3dm_write_fn)(const char* path,
                                                      const chudware_3dm_mesh* meshes,
                                                      uint64_t mesh_count);
typedef void (*chudware_3dm_free_fn)(chudware_3dm_result* result);

#ifdef __cplusplus
}
#endif
