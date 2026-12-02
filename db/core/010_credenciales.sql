-- 010 · Credenciales de acceso del personal (C0, ADR-25).
-- El personal (picker, supervisor, encargado, auditor…) entra con correo y contraseña. La contraseña se guarda solo
-- como hash scrypt con sal (core/app/acceso/claves.py); nunca en claro. Tras 5 intentos fallidos la cuenta se bloquea
-- 15 minutos. Dar de baja, restablecer o cambiar la contraseña incrementa version_sesion y anula los tokens anteriores.
-- ADMIN administra todas las cuentas; ENCARGADO da de alta pickers y supervisores de su propia tienda.

ALTER TABLE acceso.rol DROP CONSTRAINT IF EXISTS rol_rol_check;
ALTER TABLE acceso.rol ADD CONSTRAINT rol_rol_check
  CHECK (rol IN ('CLIENTE','PICKER','SUPERVISOR','ENCARGADO','RECEPCION','FINANZAS','ATENCION','AUDITOR','SERVICIO','ADMIN'));
INSERT INTO acceso.rol VALUES ('CLIENTE'),('PICKER'),('SUPERVISOR'),('ENCARGADO'),('RECEPCION'),('FINANZAS'),('ATENCION'),
                              ('AUDITOR'),('SERVICIO'),('ADMIN')
ON CONFLICT DO NOTHING;

ALTER TABLE acceso.usuario
  ADD COLUMN IF NOT EXISTS nombre             text,
  ADD COLUMN IF NOT EXISTS bloqueado_hasta    timestamptz,
  ADD COLUMN IF NOT EXISTS debe_cambiar_clave boolean NOT NULL DEFAULT true,
  ADD COLUMN IF NOT EXISTS version_sesion     integer NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS ultimo_acceso      timestamptz,
  ADD COLUMN IF NOT EXISTS clave_cambiada_en  timestamptz,
  ADD COLUMN IF NOT EXISTS creado_por         uuid;

UPDATE acceso.usuario SET nombre = split_part(correo, '@', 1) WHERE nombre IS NULL;
ALTER TABLE acceso.usuario ALTER COLUMN nombre SET NOT NULL;
ALTER TABLE acceso.usuario ADD CONSTRAINT usuario_nombre_chk CHECK (length(nombre) BETWEEN 2 AND 80);
ALTER TABLE acceso.usuario ADD CONSTRAINT usuario_correo_chk CHECK (correo = lower(correo) AND correo LIKE '%_@_%');
ALTER TABLE acceso.usuario ADD CONSTRAINT usuario_tienda_fk FOREIGN KEY (tienda_id) REFERENCES inventario.dark_store;

-- Bitácora de seguridad: quién entró, quién falló y quién administró cuentas. Solo se agrega.
CREATE TABLE acceso.evento_acceso (
  evento_id  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  usuario_id uuid REFERENCES acceso.usuario,
  correo     text,
  tipo       text NOT NULL CHECK (tipo IN ('INICIO_OK','INICIO_FALLIDO','BLOQUEO','CAMBIO_CLAVE','SALIDA',
                                             'ALTA','RESTABLECER','BAJA','REACTIVAR')),
  actor      uuid,
  detalle    text,
  creado_en  timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX evento_acceso_usuario ON acceso.evento_acceso (usuario_id, creado_en DESC);

CREATE FUNCTION acceso.evento_inmutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'La bitácora de acceso solo admite inserciones';
END $$;
CREATE TRIGGER evento_acceso_inmutable BEFORE UPDATE OR DELETE ON acceso.evento_acceso
  FOR EACH ROW EXECUTE FUNCTION acceso.evento_inmutable();
