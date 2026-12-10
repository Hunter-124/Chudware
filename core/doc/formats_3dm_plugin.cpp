// openNURBS (.3dm) plugin — the ONLY TU that includes opennurbs.h. See formats_3dm_abi.h
// for why this is a separate module and for the C ABI it exports; doc/formats.cpp loads it
// lazily from beside the engine.
//
// The extraction below is the code that used to live in doc/formats.cpp, unchanged: it reads
// the STORED ON_Mesh (m_V float32 / m_F quad/tri), the same data the rhino3dm wheel exposes,
// so the result stays bit-identical to engine/doc/formats.py::_import_3dm.
#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#endif
#include "opennurbs.h"

#include "doc/formats_3dm_abi.h"

#include <exception>
#include <new>
#include <string>
#include <vector>

#if defined(_WIN32)
#define CHUDWARE_3DM_EXPORT extern "C" __declspec(dllexport)
#else
#define CHUDWARE_3DM_EXPORT extern "C" __attribute__((visibility("default")))
#endif

namespace {

// Owns everything a chudware_3dm_result points at; chudware_3dm_free deletes it.
struct OwnedResult : chudware_3dm_result {
    std::vector<chudware_3dm_mesh> mesh_views;
    std::vector<std::string> names;
    std::vector<std::vector<float>> verts;
    std::vector<std::vector<uint32_t>> tris;
    std::string error_text;

    OwnedResult() : chudware_3dm_result{CHUDWARE_3DM_OK, nullptr, 0, nullptr} {}

    void fail(int32_t code, const char* what) {
        status = code;
        if (what != nullptr) {
            error_text = what;
            error = error_text.c_str();
        }
    }

    // Point the C views at the owned storage once every vector is final.
    void publish() {
        mesh_views.resize(names.size());
        for (std::size_t i = 0; i < names.size(); ++i) {
            chudware_3dm_mesh& v = mesh_views[i];
            v.name = names[i].data();
            v.name_len = names[i].size();
            v.verts = verts[i].data();
            v.vertex_count = verts[i].size() / 3;
            v.tris = tris[i].data();
            v.triangle_count = tris[i].size() / 3;
        }
        mesh_count = mesh_views.size();
        meshes = mesh_views.empty() ? nullptr : mesh_views.data();
    }
};

// Triangulate one ON_Mesh EXACTLY as engine/doc/formats.py::_rhino_mesh_to_arrays:
//   verts = float32 [(V.x, V.y, V.z) for each m_V]
//   for each face: a,b,c = vi[0..2], d = vi[3]; emit (a,b,c); if d != c emit (a,c,d)
// rhino3dm's Faces[fi] always yields a 4-tuple (vi[0..3]); a triangle has
// vi[3]==vi[2], so the quad test reduces to vi[3] != vi[2] — IDENTICAL to the
// oracle's `d != c`.
void on_mesh_to_arrays(const ON_Mesh& mesh, std::vector<float>& verts,
                       std::vector<uint32_t>& tris) {
    const int nv = mesh.m_V.Count();
    verts.reserve(static_cast<std::size_t>(nv) * 3);
    for (int i = 0; i < nv; ++i) {
        const ON_3fPoint& p = mesh.m_V[i];  // float32, exactly like rhino3dm's mesh.Vertices[i]
        verts.push_back(p.x);
        verts.push_back(p.y);
        verts.push_back(p.z);
    }
    const int nf = mesh.m_F.Count();
    tris.reserve(static_cast<std::size_t>(nf) * 6);
    for (int fi = 0; fi < nf; ++fi) {
        const ON_MeshFace& f = mesh.m_F[fi];
        const uint32_t a = static_cast<uint32_t>(f.vi[0]);
        const uint32_t b = static_cast<uint32_t>(f.vi[1]);
        const uint32_t c = static_cast<uint32_t>(f.vi[2]);
        const uint32_t d = static_cast<uint32_t>(f.vi[3]);
        tris.push_back(a);
        tris.push_back(b);
        tris.push_back(c);
        if (d != c) {  // a real quad → second triangle (a, c, d)
            tris.push_back(a);
            tris.push_back(c);
            tris.push_back(d);
        }
    }
}

// Iterates model objects in the SAME order rhino3dm's `model.Objects` does —
// ONX_ModelComponentIterator over ON_ModelComponent::Type::ModelGeometry (manifest order;
// RenderLights, which follow in rhino3dm's order, carry no mesh and are skipped anyway).
// For each object: if the geometry is an ON_Mesh, use it; if an ON_Extrusion, pull its
// CACHED render mesh (ON::any_mesh — the same stored mesh GetMesh(MeshType.Any) returns;
// NO meshing is performed); skip when there is no mesh / 0 verts / 0 faces. The name is
// the object attribute name (empty when unset; the engine substitutes "<stem>_<n>").
void read_objects(const char* path, OwnedResult& out) {
    ONX_Model model;
    if (!model.Read(path, nullptr)) {
        out.fail(CHUDWARE_3DM_READ_FAILED, nullptr);
        return;
    }
    ONX_ModelComponentIterator it(model, ON_ModelComponent::Type::ModelGeometry);
    for (ON_ModelComponentReference cref = it.FirstComponentReference();
         !cref.IsEmpty(); cref = it.NextComponentReference()) {
        const ON_ModelGeometryComponent* gc =
            ON_ModelGeometryComponent::Cast(cref.ModelComponent());
        if (nullptr == gc) continue;
        const ON_Geometry* g = gc->Geometry(nullptr);
        if (nullptr == g) continue;

        const ON_Mesh* mesh = ON_Mesh::Cast(g);
        if (nullptr == mesh) {
            const ON_Extrusion* ext = ON_Extrusion::Cast(g);
            if (nullptr != ext)
                mesh = ext->m_mesh_cache.Mesh(ON::any_mesh);  // cached render mesh; no generation
        }
        if (nullptr == mesh || mesh->m_V.Count() == 0 || mesh->m_F.Count() == 0)
            continue;  // matches the oracle's skip (no mesh / 0 verts / 0 faces)

        const ON_3dmObjectAttributes* attrs = gc->Attributes(nullptr);
        std::string name;
        if (nullptr != attrs && attrs->m_name.IsNotEmpty()) {
            // ON_wString -> UTF-8, matching the Python str the oracle reads from
            // obj.Attributes.Name. ON_String(const ON_wString&) does the UTF-16->UTF-8
            // conversion.
            ON_String s(attrs->m_name);
            if (s.Array() != nullptr && s.Length() > 0)
                name.assign(s.Array(), static_cast<std::size_t>(s.Length()));
        }
        out.names.push_back(std::move(name));
        out.verts.emplace_back();
        out.tris.emplace_back();
        on_mesh_to_arrays(*mesh, out.verts.back(), out.tris.back());
    }
}

// Mirrors engine/doc/formats.py::_export_3dm: one ON_Mesh per body (vertices via
// SetVertex(ON_3fPoint) == float32, faces via SetTriangle), added with
// ON_3dmObjectAttributes(name) and written with ONX_Model::Write(version=0) — the same
// archive rhino3dm's File3dm.Write(path, 0) produces. The engine drops empty meshes first.
void write_meshes(const char* path, const chudware_3dm_mesh* meshes, uint64_t count,
                  OwnedResult& out) {
    ONX_Model model;
    for (uint64_t k = 0; k < count; ++k) {
        const chudware_3dm_mesh& m = meshes[k];
        ON_Mesh on_mesh;
        for (uint64_t i = 0; i < m.vertex_count; ++i) {
            // float32 store, exactly like rhino3dm's Mesh.Vertices.Add(x,y,z)
            // (which builds an ON_3fPoint(float,float,float)).
            on_mesh.SetVertex(static_cast<int>(i),
                              ON_3fPoint(m.verts[3 * i], m.verts[3 * i + 1], m.verts[3 * i + 2]));
        }
        for (uint64_t i = 0; i < m.triangle_count; ++i) {
            // SetTriangle(idx, a, b, c) is the ON-level equivalent of rhino3dm's
            // Mesh.Faces.AddFace(a,b,c) -> SetQuad(idx,a,b,c,c): a tri with vi[3]==vi[2].
            on_mesh.SetTriangle(static_cast<int>(i),
                                static_cast<int>(m.tris[3 * i]),
                                static_cast<int>(m.tris[3 * i + 1]),
                                static_cast<int>(m.tris[3 * i + 2]));
        }
        ON_3dmObjectAttributes attr;
        const std::string name(m.name != nullptr ? m.name : "",
                               static_cast<std::size_t>(m.name_len));
        ON_wString wname(name.c_str());  // UTF-8 (char) -> ON_wString
        attr.m_name = wname;
        model.AddModelGeometryComponent(&on_mesh, &attr);
    }
    if (!model.Write(path, 0)) out.fail(CHUDWARE_3DM_WRITE_FAILED, nullptr);
}

}  // namespace

CHUDWARE_3DM_EXPORT int32_t chudware_3dm_abi_version(void) {
    return CHUDWARE_3DM_ABI_VERSION;
}

CHUDWARE_3DM_EXPORT chudware_3dm_result* chudware_3dm_read(const char* path) {
    OwnedResult* out = new (std::nothrow) OwnedResult();
    if (out == nullptr) return nullptr;
    try {
        read_objects(path != nullptr ? path : "", *out);
        if (out->status == CHUDWARE_3DM_OK) out->publish();
    } catch (const std::exception& e) {
        out->fail(CHUDWARE_3DM_INTERNAL, e.what());
    } catch (...) {
        out->fail(CHUDWARE_3DM_INTERNAL, "unknown exception in the openNURBS reader");
    }
    return out;
}

CHUDWARE_3DM_EXPORT chudware_3dm_result* chudware_3dm_write(const char* path,
                                                           const chudware_3dm_mesh* meshes,
                                                           uint64_t mesh_count) {
    OwnedResult* out = new (std::nothrow) OwnedResult();
    if (out == nullptr) return nullptr;
    try {
        write_meshes(path != nullptr ? path : "", meshes, meshes != nullptr ? mesh_count : 0,
                     *out);
    } catch (const std::exception& e) {
        out->fail(CHUDWARE_3DM_INTERNAL, e.what());
    } catch (...) {
        out->fail(CHUDWARE_3DM_INTERNAL, "unknown exception in the openNURBS writer");
    }
    return out;
}

CHUDWARE_3DM_EXPORT void chudware_3dm_free(chudware_3dm_result* result) {
    delete static_cast<OwnedResult*>(result);
}
