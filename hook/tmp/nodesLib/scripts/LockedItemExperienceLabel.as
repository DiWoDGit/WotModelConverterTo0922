package
{
   import net.wg.gui.lobby.techtree.controls.ExperienceLabel;
   
   [Embed(source="/_assets/assets.swf", symbol="symbol135")]
   public dynamic class LockedItemExperienceLabel extends ExperienceLabel
   {
      
      public function LockedItemExperienceLabel()
      {
         super();
         this.__setProp_xpIcon_LockedItemExperienceLabel_xpIcon_0();
      }
      
      internal function __setProp_xpIcon_LockedItemExperienceLabel_xpIcon_0() : *
      {
         try
         {
            xpIcon["componentInspectorSetting"] = true;
         }
         catch(e:Error)
         {
         }
         xpIcon.UIID = 19529734;
         xpIcon.enabled = true;
         xpIcon.enableInitCallback = false;
         xpIcon.type = "cost";
         xpIcon.visible = true;
         try
         {
            xpIcon["componentInspectorSetting"] = false;
         }
         catch(e:Error)
         {
         }
      }
   }
}

